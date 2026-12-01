"""Tests for atomic .at5p install and transactional Presets.db UPSERT."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from at5_forge.constants import DB_INSTRUMENT_ELECTRIC_GUITAR, DB_LOOKUP_NONE
from at5_forge.vst3.db_sync import install_preset_to_amplitube
from tests.conftest import make_synthetic_at5p_v2


def _create_pxc_db(db_path: Path) -> None:
    con = sqlite3.connect(db_path)
    con.execute(
        """
        CREATE TABLE pXcPresets (
            Id integer PRIMARY KEY AUTOINCREMENT NOT NULL,
            UserId varchar(25) NOT NULL DEFAULT '',
            Product varchar(2) NOT NULL DEFAULT '',
            OriginalFileName varchar(255) UNIQUE,
            FileFolder varchar(255) DEFAULT '',
            Favorite integer DEFAULT 0,
            Date date DEFAULT CURRENT_TIMESTAMP,
            Name varchar(64) NOT NULL DEFAULT '',
            Description text,
            Downloads integer DEFAULT NULL,
            Keywords varchar(255) DEFAULT '',
            Song varchar(255) DEFAULT '',
            Album varchar(255) DEFAULT '',
            ATInstrumentsType integer DEFAULT NULL,
            ATPickupType integer DEFAULT NULL,
            ATPickupPositions integer DEFAULT NULL,
            ATSoundCharacter integer DEFAULT NULL,
            ATGenre integer DEFAULT NULL,
            SongStructureElement integer DEFAULT NULL,
            MadeWith varchar(128) DEFAULT '',
            tstamp timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
            ATInstrument INTEGER DEFAULT NULL
        )
        """
    )
    con.commit()
    con.close()


def test_install_preset_upsert_idempotent_and_handles_lock_gracefully(tmp_path: Path) -> None:
    db_path = tmp_path / "Presets.db"
    _create_pxc_db(db_path)
    dest = tmp_path / "Presets" / "MyTone.at5p"
    xml = make_synthetic_at5p_v2(description="First")

    res1 = install_preset_to_amplitube(xml, dest, presets_db_path=db_path)
    assert res1.db_updated is True
    assert res1.warning is None
    assert dest.is_file()

    # Re-install same path -> UPSERT must keep exactly 1 row!
    xml2 = make_synthetic_at5p_v2(description="Updated")
    res2 = install_preset_to_amplitube(xml2, dest, presets_db_path=db_path)
    assert res2.db_updated is True

    con = sqlite3.connect(db_path)
    rows = con.execute(
        "SELECT OriginalFileName, FileFolder, Name, Description, ATInstrument, ATInstrumentsType FROM pXcPresets"
    ).fetchall()
    con.close()
    assert len(rows) == 1
    assert rows[0][0] == str(dest.resolve())
    assert rows[0][1] == str(dest.resolve().parent)
    assert rows[0][2] == "MyTone"
    assert rows[0][3] == "Updated"
    assert rows[0][4] == DB_INSTRUMENT_ELECTRIC_GUITAR
    assert rows[0][5] == DB_LOOKUP_NONE

    # Simulate AT5 holding an exclusive lock -> atomic file still written, non-fatal warning
    lock_con = sqlite3.connect(db_path)
    lock_con.execute("BEGIN EXCLUSIVE")
    try:
        res_locked = install_preset_to_amplitube(xml2, dest, presets_db_path=db_path)
        assert res_locked.db_updated is False
        assert res_locked.warning is not None
    finally:
        lock_con.rollback()
        lock_con.close()

    # Missing Presets.db returns warning cleanly; None skips DB; corrupt schema rolls back cleanly
    res_missing = install_preset_to_amplitube(xml2, dest, presets_db_path=tmp_path / "nonexistent.db")
    assert res_missing.db_updated is False and res_missing.warning is not None
    res_none = install_preset_to_amplitube(xml2, dest, presets_db_path=None)
    assert res_none.db_path is None and res_none.db_updated is False

    bad_db = tmp_path / "BadSchema.db"
    sqlite3.connect(bad_db).close()
    res_bad = install_preset_to_amplitube(xml2, dest, presets_db_path=bad_db)
    assert res_bad.db_updated is False and res_bad.warning is not None
