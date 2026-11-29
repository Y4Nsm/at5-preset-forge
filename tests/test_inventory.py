"""Unit tests for corpus mining, inventory init (--no-pak), and 3-level query."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from at5_forge.inventory.corpus_miner import mine_presets_corpus
from at5_forge.inventory.init_cmd import build_inventory
from at5_forge.inventory.models import GearItem, InventoryDocument, ParamSpec, allocate_slug
from at5_forge.inventory.query import (
    inventory_inspect,
    inventory_search,
    inventory_summary,
    suggest_similar,
)
from at5_forge.paths import resolve_paths
from tests.conftest import (
    make_synthetic_at4_legacy,
    make_synthetic_at5p_v1,
    make_synthetic_at5p_v2,
)
from tests.test_pak_reader import _build_synthetic_pak


def test_corpus_miner_skips_at4_legacy_and_mines_params(tmp_path: Path) -> None:
    presets = tmp_path / "Presets"
    presets.mkdir()
    (presets / "modern_v2.at5p").write_text(make_synthetic_at5p_v2(), encoding="utf-8")
    (presets / "modern_v1.at5p").write_text(make_synthetic_at5p_v1(), encoding="utf-8")
    (presets / "legacy_at4.at5p").write_text(make_synthetic_at4_legacy(), encoding="utf-8")

    db_path = tmp_path / "Presets.db"
    con = sqlite3.connect(db_path)
    con.execute("CREATE TABLE pXcPresets (Id INTEGER PRIMARY KEY, Name TEXT)")
    con.execute("INSERT INTO pXcPresets (Name) VALUES ('A'), ('B'), ('C')")
    con.commit()
    con.close()

    res = mine_presets_corpus(presets, db_path)
    assert res.scanned_files == 3
    assert res.at5_v2_count == 1
    assert res.at5_v1_count == 1
    assert res.skipped_at4_legacy == 1
    assert res.db_preset_count == 3

    rack_items = [it for (cat, _), it in res.items.items() if cat == "rack"]
    assert rack_items
    assert "PealReduction" in rack_items[0].params
    assert rack_items[0].params["PealReduction"].to_spec().has_typo_alias == "PeakReduction"


def test_build_inventory_with_and_without_pak_and_queries(tmp_path: Path) -> None:
    presets = tmp_path / "Presets"
    presets.mkdir()
    (presets / "tone.at5p").write_text(make_synthetic_at5p_v2(), encoding="utf-8")

    pak = _build_synthetic_pak(
        tmp_path / "AmpliTube 5.pak",
        {
            "GearInfo/Amps.json": b'{"Models": [{"Name": "British Tube Lead 2", "ShortName": "Brit 2", "Guid": "00000000-0000-0000-0000-000000000010"}]}',
            "GearInfo/Cabs.json": b'{"Models": [{"Name": "4x12 Brit 8000", "Guid": "00000000-0000-0000-0000-000000000020"}]}',
            "GearInfo/Speakers.json": b'{"Models": [{"Name": "Brit Green 25", "Guid": "00000000-0000-0000-0000-000000000030"}]}',
            "GearInfo/Mics.json": b'{"Models": [{"Name": "Dynamic 57", "Guid": "00000000-0000-0000-0000-000000000040"}]}',
            "GearInfo/Rooms.json": b'{"Models": [{"Name": "Mid Studio"}]}',
            "GearInfo/RoomMics.json": b'{"Models": [{"Name": "Condenser 87", "Guid": "00000000-0000-0000-0000-000000000080"}]}',
            "GearInfo/Stomps.json": b'{"Models": [{"Name": "OverScream", "Guid": "00000000-0000-0000-0000-000000000050", "LargePedal": "0"}]}',
            "GearInfo/Racks.json": b'{"Models": [{"Name": "Limiter Rack", "Guid": "00000000-0000-0000-0000-000000000060"}]}',
        },
    )

    paths = resolve_paths(
        env={
            "AT5_DATA_DIR": str(tmp_path / "data"),
            "AT5_CACHE_DIR": str(tmp_path / "cache"),
            "AT5_PRESETS_DIR": str(presets),
            "AT5_PAK_PATH": str(pak),
        }
    )

    doc_pak, out_p = build_inventory(paths, no_pak=False)
    assert out_p.is_file()
    assert doc_pak.sources["pak_used"] is True
    assert "british-tube-lead-2" in doc_pak.items
    assert "overscream" in doc_pak.items
    assert "Gain" in doc_pak.items["british-tube-lead-2"].params

    # 3-level query size budgets
    summary_json = json.dumps(inventory_summary(doc_pak))
    assert len(summary_json.encode("utf-8")) < 500

    hits = inventory_search(doc_pak, category="amp", query="brit", limit=15)
    assert len(hits) == 1
    assert hits[0]["slug"] == "british-tube-lead-2"
    assert len(json.dumps(hits).encode("utf-8")) < 1500

    detail = inventory_inspect(doc_pak, "limiter-rack")
    assert "PealReduction" in detail["params"]

    # --no-pak fallback
    doc_nopak, _ = build_inventory(paths, no_pak=True, output_path=tmp_path / "nopak.json")
    assert doc_nopak.sources["pak_used"] is False
    assert any(it.category == "amp" for it in doc_nopak.items.values())


def test_slug_disambiguation_and_typo_suggestions() -> None:
    used: set[str] = set()
    s1 = allocate_slug("Crunch", "amp", "00000000-0000-0000-0000-000000000001", used)
    s2 = allocate_slug("Crunch", "stomp", "00000000-0000-0000-0000-000000000002", used)
    s3 = allocate_slug("Crunch", "stomp", "abcdef00-0000-0000-0000-000000000003", used)
    assert s1 == "crunch"
    assert s2 == "crunch-stomp"
    assert s3 == "crunch-stomp-abcdef"

    sug = suggest_similar(
        "PeakReduction",
        ["Bypass", "Output", "PealReduction", "LimitOnOff"],
        alias_map={"PealReduction": "PeakReduction"},
    )
    assert sug[0] == "PealReduction"

    doc = InventoryDocument(
        generated_at="2026-11-29T00:00:00Z",
        items={
            "x": GearItem(
                slug="x",
                display_name="X",
                category="rack",
                guid="00000000-0000-0000-0000-000000000001",
                params={"PealReduction": ParamSpec(key="PealReduction", has_typo_alias="PeakReduction")},
            )
        },
    )
    assert inventory_summary(doc)["total_items"] == 1
