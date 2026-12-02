"""Tests for Version='2' XML compilation and raw_state injection compatibility."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from at5_forge.codec.raw_state import inject_preset_into_raw_state, parse_raw_state
from at5_forge.codec.xml_io import detect_preset_schema_variant
from at5_forge.compiler.compile_at5p import CompileError, compile_blueprint_to_file, compile_blueprint_to_xml
from at5_forge.constants import AT5_ROOT_CHILD_TAGS, EMPTY_SLOT_GUID, STUDIO_V2_ATTRS
from at5_forge.ir.blueprint import PresetBlueprint, load_blueprint_yaml
from at5_forge.templates import scaffold_preset_workspace
from tests.test_ir_and_validator import _make_sample_inventory


def test_compile_blueprint_emits_clean_v2_and_injects_into_raw_state(
    tmp_path: Path, synthetic_raw_state: bytes
) -> None:
    scaffold_preset_workspace(tmp_path / "ws", "CompileTest")
    bp = load_blueprint_yaml(tmp_path / "ws" / "03-at5-blueprint.yaml")
    # Add second mic + RackMaster with IK typo PealReduction
    bp_dict = bp.model_dump()
    bp_dict["rig"]["cab"]["mic_1"] = {
        "model": "dynamic-57",
        "enabled": True,
        "level_db": -6.0,
        "pan": 0.35,
        "x_axis": 0.12,
        "y_axis": -0.06,
        "distance": 0.18,
        "angle": 1,
        "speaker_index": 1,
    }
    bp_dict["rig"]["rack_master"] = [{"model": "limiter-rack", "params": {"PealReduction": 24.0}}]
    bp_full = PresetBlueprint.model_validate(bp_dict)

    inv = _make_sample_inventory()
    out_at5p = compile_blueprint_to_file(
        bp_full,
        inv,
        tmp_path / "out" / "CompileTest.at5p",
        preset_guid="00000000-0000-0000-0000-000000000999",
    )
    xml_text = out_at5p.read_text(encoding="utf-8")
    root = ET.fromstring(xml_text)

    assert detect_preset_schema_variant(root) == "at5_v2"
    assert [c.tag for c in root] == list(AT5_ROOT_CHILD_TAGS)
    assert root.attrib["GUID"] == "00000000-0000-0000-0000-000000000999"

    # CabA has exact 8 attributes, SpeakerModel0..3 replicated without hyphens
    cab_a = root.find("CabA")
    assert cab_a is not None
    assert len(cab_a.attrib) == 8
    for i in range(4):
        assert cab_a.attrib[f"SpeakerModel{i}"] == "00000000000000000000000000000030"

    # Cab inner has exact 16 attributes + Mic1Angle=1
    cab_in = cab_a.find("Cab")
    assert cab_in is not None
    assert len(cab_in.attrib) == 16
    assert cab_in.attrib["Mic0Angle"] == "0"
    assert cab_in.attrib["Mic1Angle"] == "1"

    # Studio has exact 100 attributes and Phase 0 pan scales
    studio = root.find("Studio")
    assert studio is not None
    assert tuple(studio.attrib.keys()) == STUDIO_V2_ATTRS
    assert studio.attrib["Cab1_Mic1_Pan"] == "0"
    assert studio.attrib["Cab1_Mic2_Pan"] == "0.35"
    assert studio.attrib["DI_Pan"] == "0.5"
    assert studio.attrib["DI_Mute"] == "1"

    # Unused slots padded with EMPTY_SLOT_GUID, inactive branches muted/bypassed
    stomp_a1 = root.find("StompA1")
    assert stomp_a1 is not None
    assert stomp_a1.attrib["Stomp1"] == EMPTY_SLOT_GUID
    amp_b = root.find("AmpB")
    assert amp_b is not None and amp_b.attrib["Bypass"] == "1" and amp_b.attrib["Mute"] == "1"
    assert "PealReduction" in xml_text

    # Compatible with Milestone 0 raw_state injector
    injected = inject_preset_into_raw_state(synthetic_raw_state, xml_text, preset_name="CompileTest")
    env = parse_raw_state(injected)
    prog_root = ET.fromstring(env.preset_data)
    assert prog_root.tag == "Program"
    assert prog_root.attrib["PresetPath"] == ""

    # Output element carries rig.output_level once (Studio OutputVolume stays unity) and MetaInfo has full fields
    out_el = root.find("Output")
    meta_el = root.find("MetaInfo")
    assert studio.attrib["OutputVolume"] == "1"
    assert out_el is not None and out_el.attrib["Output"] == "1"
    assert meta_el is not None
    for key in ("Artist", "Band", "Song", "SongStructureElement"):
        assert key in meta_el.attrib

    bp_trim = PresetBlueprint.model_validate({**bp_full.model_dump(), "rig": {**bp_full.model_dump()["rig"], "output_level": 0.7}})
    trim_root = ET.fromstring(compile_blueprint_to_xml(bp_trim, inv))
    trim_studio = trim_root.find("Studio")
    trim_out = trim_root.find("Output")
    assert trim_studio is not None and trim_studio.attrib["OutputVolume"] == "1"
    assert trim_out is not None and trim_out.attrib["Output"] == "0.7"

    # 2-speaker cab maps [A, B] -> [A, A, B, B] and MetaInfo preserves Artist/Band/Song/SongStructureElement
    inv.items["brit-v30"] = inv.items["brit-green"].model_copy(
        update={"slug": "brit-v30", "display_name": "Brit V30", "guid": "00000000000000000000000000000031"}
    )
    d2 = bp_full.model_dump()
    d2["rig"]["cab"]["speakers"] = ["brit-green", "brit-v30"]
    d2["meta"].update({"artist": "ArtistX", "band": "BandY", "song": "SongZ", "song_structure_element": "Intro"})
    root2 = ET.fromstring(compile_blueprint_to_xml(PresetBlueprint.model_validate(d2), inv))
    cab2 = root2.find("CabA")
    meta2 = root2.find("MetaInfo")
    assert cab2 is not None
    assert [cab2.attrib[f"SpeakerModel{i}"] for i in range(4)] == [
        "00000000000000000000000000000030",
        "00000000000000000000000000000030",
        "00000000000000000000000000000031",
        "00000000000000000000000000000031",
    ]
    assert meta2 is not None
    assert meta2.attrib["Artist"] == "ArtistX"
    assert meta2.attrib["Band"] == "BandY"
    assert meta2.attrib["Song"] == "SongZ"
    assert meta2.attrib["SongStructureElement"] == "Intro"


def test_validator_warns_on_empty_cab_speakers(tmp_path: Path) -> None:
    from at5_forge.ir.validator import validate_blueprint

    scaffold_preset_workspace(tmp_path / "ws", "EmptySpk")
    bp = load_blueprint_yaml(tmp_path / "ws" / "03-at5-blueprint.yaml")
    d = bp.model_dump()
    d["rig"]["cab"]["speakers"] = []
    res = validate_blueprint(PresetBlueprint.model_validate(d), _make_sample_inventory())
    assert res.ok is True
    assert any(w.code == "EMPTY_CAB_SPEAKERS" for w in res.warnings)


def test_compile_rejects_invalid_blueprint(tmp_path: Path) -> None:
    scaffold_preset_workspace(tmp_path / "ws", "Bad")
    bp = load_blueprint_yaml(tmp_path / "ws" / "03-at5-blueprint.yaml")
    with pytest.raises(CompileError):
        compile_blueprint_to_xml(bp, _make_sample_inventory(authorized_amp=False))
