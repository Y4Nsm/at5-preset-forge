"""Atomic .at5p installation and transactional Presets.db UPSERT (Gate 0.7 verified)."""

from __future__ import annotations

import sqlite3
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from at5_forge.codec.xml_io import write_at5p_atomic
from at5_forge.constants import DB_INSTRUMENT_ELECTRIC_GUITAR, DB_LOOKUP_NONE


@dataclass(frozen=True, slots=True)
class InstallResult:
    """Summary of installing an .at5p preset and updating Presets.db."""

    preset_path: Path
    db_path: Path | None
    db_updated: bool
    warning: str | None = None


def upsert_preset_db(db_path: Path, preset_file: Path, preset_name: str, *, description: str = "", keywords: str = "") -> tuple[bool, str | None]:
    """Perform transactional BEGIN IMMEDIATE UPSERT into pXcPresets; warn non-fatally if locked."""
    if not db_path.is_file():
        return False, f"Presets.db not found at {db_path}; skipped DB registration (AT5 will index on boot)."

    norm_file = str(preset_file.resolve())
    norm_folder = str(preset_file.resolve().parent)

    try:
        con = sqlite3.connect(str(db_path), timeout=2.0)
        try:
            con.execute("BEGIN IMMEDIATE")
            con.execute(
                """
                INSERT INTO pXcPresets (
                    UserId, Product, OriginalFileName, FileFolder, Favorite, Name,
                    Description, Keywords, Song, Album,
                    ATInstrumentsType, ATPickupType, ATPickupPositions,
                    ATSoundCharacter, ATGenre, SongStructureElement, MadeWith, ATInstrument
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(OriginalFileName) DO UPDATE SET
                    FileFolder = excluded.FileFolder,
                    Name = excluded.Name,
                    Description = excluded.Description,
                    Keywords = excluded.Keywords,
                    ATInstrument = excluded.ATInstrument,
                    tstamp = CURRENT_TIMESTAMP
                """,
                (
                    "",
                    "",
                    norm_file,
                    norm_folder,
                    0,
                    preset_name[:64],
                    description,
                    keywords,
                    "",
                    "",
                    DB_LOOKUP_NONE,
                    DB_LOOKUP_NONE,
                    DB_LOOKUP_NONE,
                    DB_LOOKUP_NONE,
                    DB_LOOKUP_NONE,
                    DB_LOOKUP_NONE,
                    "",
                    DB_INSTRUMENT_ELECTRIC_GUITAR,
                ),
            )
            con.commit()
            return True, None
        except sqlite3.Error as exc:
            try:
                con.rollback()
            except sqlite3.Error:
                pass
            return False, f"Presets.db busy or incompatible ({exc}); .at5p written and will auto-index on AT5 boot."
        finally:
            con.close()
    except sqlite3.Error as exc:
        return False, f"Could not open Presets.db ({exc}); .at5p written."


def install_preset_to_amplitube(
    xml_text: str,
    dest_file: Path,
    *,
    presets_db_path: Path | None = None,
) -> InstallResult:
    """Write .at5p atomically to dest_file and perform safe Presets.db UPSERT if available."""
    write_at5p_atomic(dest_file, xml_text)
    root = ET.fromstring(xml_text)
    meta = root.find("MetaInfo")
    desc = meta.attrib.get("Description", "") if meta is not None else ""
    keywords = meta.attrib.get("KeyWords", "") if meta is not None else ""
    preset_name = dest_file.stem

    if presets_db_path is None:
        return InstallResult(preset_path=dest_file, db_path=None, db_updated=False, warning=None)
    updated, warn = upsert_preset_db(presets_db_path, dest_file, preset_name, description=desc, keywords=keywords)
    return InstallResult(preset_path=dest_file, db_path=presets_db_path, db_updated=updated, warning=warn)
