"""Atomic .at5p installation and transactional Presets.db UPSERT (Gate 0.7 verified)."""

from __future__ import annotations

import shutil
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


def _lookup_id(con: sqlite3.Connection, table: str, text: str) -> int:
    if not text or text == "None":
        return DB_LOOKUP_NONE
    try:
        row = con.execute(
            f'SELECT Id FROM "{table}" WHERE lower(Description) = lower(?) LIMIT 1',
            (text.strip(),),
        ).fetchone()
        return int(row[0]) if row is not None else DB_LOOKUP_NONE
    except sqlite3.Error:
        return DB_LOOKUP_NONE


def _backup_db_once(db_path: Path) -> None:
    try:
        if db_path.stat().st_size > 0:
            shutil.copy2(db_path, db_path.with_name(f"{db_path.name}.at5forge.bak"))
    except OSError:
        pass


def upsert_preset_db(
    db_path: Path,
    preset_file: Path,
    preset_name: str,
    *,
    description: str = "",
    keywords: str = "",
    meta_attrs: dict[str, str] | None = None,
) -> tuple[bool, str | None]:
    """Perform transactional BEGIN IMMEDIATE UPSERT into pXcPresets; warn non-fatally if locked."""
    if not db_path.is_file():
        return False, f"Presets.db not found at {db_path}; skipped DB registration (AT5 will index on boot)."

    norm_file = str(preset_file.resolve())
    norm_folder = str(preset_file.resolve().parent)
    meta = meta_attrs or {}
    _backup_db_once(db_path)

    try:
        con = sqlite3.connect(str(db_path), timeout=2.0)
        try:
            con.execute("BEGIN IMMEDIATE")
            inst_type = _lookup_id(con, "pXcATInstrumentsType", meta.get("Body", ""))
            pickup_type = _lookup_id(con, "pXcATPickupType", meta.get("Instrument", ""))
            pickup_pos = _lookup_id(con, "pXcPickupPositions", meta.get("PickUpPosition", ""))
            sound_char = _lookup_id(con, "pXcATSoundCharacters", meta.get("SoundCharacter", ""))
            genre_id = _lookup_id(con, "pXcGenre", meta.get("Style", ""))
            struct_id = _lookup_id(con, "pXcSongStructureElements", meta.get("SongStructureElement", ""))
            song_str = meta.get("Song", "")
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
                    Song = excluded.Song,
                    ATInstrumentsType = excluded.ATInstrumentsType,
                    ATPickupType = excluded.ATPickupType,
                    ATPickupPositions = excluded.ATPickupPositions,
                    ATSoundCharacter = excluded.ATSoundCharacter,
                    ATGenre = excluded.ATGenre,
                    SongStructureElement = excluded.SongStructureElement,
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
                    song_str,
                    "",
                    inst_type,
                    pickup_type,
                    pickup_pos,
                    sound_char,
                    genre_id,
                    struct_id,
                    "",
                    DB_INSTRUMENT_ELECTRIC_GUITAR,
                ),
            )
            con.commit()
            qc = con.execute("PRAGMA quick_check").fetchone()
            qc_warn = None if (qc and qc[0] == "ok") else f"Presets.db quick_check warning: {qc}"
            return True, qc_warn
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
    meta_attrs = dict(meta.attrib) if meta is not None else {}
    desc = meta_attrs.get("Description", "")
    keywords = meta_attrs.get("KeyWords", "")
    preset_name = dest_file.stem

    if presets_db_path is None:
        return InstallResult(preset_path=dest_file, db_path=None, db_updated=False, warning=None)
    updated, warn = upsert_preset_db(
        presets_db_path, dest_file, preset_name, description=desc, keywords=keywords, meta_attrs=meta_attrs
    )
    return InstallResult(preset_path=dest_file, db_path=presets_db_path, db_updated=updated, warning=warn)
