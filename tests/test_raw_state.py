"""Round-trip, 64KB+ coupled-length, UTF-8, and error-handling tests for raw_state."""

from __future__ import annotations

import struct
import xml.etree.ElementTree as ET

import pytest

from at5_forge.codec.juce_b64 import CodecError
from at5_forge.codec.raw_state import (
    build_raw_state,
    extract_preset_from_raw_state,
    inject_preset_into_raw_state,
    parse_raw_state,
    preset_xml_to_program_xml,
    program_xml_to_preset_xml,
)
from tests.conftest import make_synthetic_at5p_v2


def test_raw_state_exact_byte_for_byte_roundtrip(synthetic_raw_state: bytes) -> None:
    env = parse_raw_state(synthetic_raw_state)
    rebuilt = build_raw_state(env)
    assert rebuilt == synthetic_raw_state
    assert env.bypass is False
    assert "Version=\"2\"" in env.preset_data


def test_raw_state_crosses_255_and_65535_boundaries_both_ways(synthetic_raw_state: bytes) -> None:
    # Grow payload past 65,535 bytes (75 KB+) with UTF-8 non-ASCII characters
    big_desc = "Café — Crème 日本語 " + ("Z" * 72000)
    big_preset = make_synthetic_at5p_v2(description=big_desc)
    big_blob = inject_preset_into_raw_state(
        synthetic_raw_state,
        big_preset,
        preset_name="Café — Crème 日本語",
        preset_path="",
        bypass=False,
    )
    env_big = parse_raw_state(big_blob)
    assert len(env_big.preset_data.encode("utf-8")) > 65535
    root_big = ET.fromstring(env_big.preset_data)
    assert root_big.tag == "Program"
    assert root_big.attrib["Version"] == "2"
    assert root_big.attrib["PresetName"] == "Café — Crème 日本語"
    assert root_big.attrib["PresetPath"] == ""
    assert root_big.find("Settings") is not None
    assert root_big.find("Automation") is not None
    meta_big = root_big.find("MetaInfo")
    assert meta_big is not None
    assert meta_big.attrib["Description"] == big_desc

    # Shrink back below 65,535 bytes and verify coupled length recomputation
    small_preset = make_synthetic_at5p_v2(description="Small")
    small_blob = inject_preset_into_raw_state(big_blob, small_preset, preset_name="Small")
    env_small = parse_raw_state(small_blob)
    assert len(env_small.preset_data.encode("utf-8")) < 65535
    assert build_raw_state(env_small) == small_blob


def test_bypass_toggle_preserves_valid_juce_private_data(synthetic_raw_state: bytes) -> None:
    env = parse_raw_state(synthetic_raw_state)
    assert env.bypass is False
    env.set_bypass(True)
    blob_bypassed = build_raw_state(env)
    env2 = parse_raw_state(blob_bypassed)
    assert env2.bypass is True
    assert env2.private_vt is not None
    assert env2.serialize_trailer().endswith(b"JUCEPrivateData")


def test_preset_program_roundtrip_sanitizes_runtime_tags(synthetic_raw_state: bytes) -> None:
    env = parse_raw_state(synthetic_raw_state)
    disk_xml = make_synthetic_at5p_v2(description="Roundtrip")
    prog_xml = preset_xml_to_program_xml(disk_xml, env.preset_data, preset_name="MyTone", preset_path="")
    prog_root = ET.fromstring(prog_xml)
    assert prog_root.tag == "Program"
    assert prog_root.attrib["PresetPath"] == ""
    assert prog_root.find("Settings") is not None
    assert prog_root.find("Automation") is not None

    extracted = program_xml_to_preset_xml(prog_xml)
    ext_root = ET.fromstring(extracted)
    assert ext_root.tag == "Preset"
    assert "PresetName" not in ext_root.attrib
    assert "PresetPath" not in ext_root.attrib
    assert ext_root.find("Settings") is None
    assert ext_root.find("Automation") is None

    extracted_from_blob = extract_preset_from_raw_state(
        inject_preset_into_raw_state(synthetic_raw_state, disk_xml, preset_name="MyTone")
    )
    assert ET.fromstring(extracted_from_blob).tag == "Preset"


def test_raw_state_rejects_corrupt_envelopes(synthetic_raw_state: bytes) -> None:
    with pytest.raises(CodecError):
        parse_raw_state(b"BAD!" + synthetic_raw_state[4:])
    # Truncated outer length
    bad_len = b"VC2!" + struct.pack("<I", 999999) + synthetic_raw_state[8:]
    with pytest.raises(CodecError):
        parse_raw_state(bad_len)
    # Missing IComponent
    bad_xml = b'<?xml version="1.0"?><VST3PluginState></VST3PluginState>'
    with pytest.raises(CodecError):
        parse_raw_state(b"VC2!" + struct.pack("<I", len(bad_xml)) + bad_xml + b"\x00")
