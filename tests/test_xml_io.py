"""Tests for XML schema variant detection, speaker GUID normalization, and atomic writes."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from at5_forge.codec.juce_b64 import CodecError
from at5_forge.codec.xml_io import (
    detect_preset_schema_variant,
    is_at5_modern_preset,
    normalize_speaker_guid,
    parse_at5p_xml,
    serialize_at5p_xml,
    write_at5p_atomic,
)
from at5_forge.constants import AT5_ROOT_CHILD_TAGS
from tests.conftest import (
    make_synthetic_at4_legacy,
    make_synthetic_at5p_v1,
    make_synthetic_at5p_v2,
)


def test_detect_schema_variants() -> None:
    v2 = parse_at5p_xml(make_synthetic_at5p_v2())
    v1 = parse_at5p_xml(make_synthetic_at5p_v1())
    at4 = parse_at5p_xml(make_synthetic_at4_legacy())
    unknown = parse_at5p_xml("<Other/>")

    assert detect_preset_schema_variant(v2) == "at5_v2"
    assert detect_preset_schema_variant(v1) == "at5_v1"
    assert detect_preset_schema_variant(at4) == "at4_legacy"
    assert detect_preset_schema_variant(unknown) == "unknown"

    assert is_at5_modern_preset(v2) is True
    assert is_at5_modern_preset(v1) is True
    assert is_at5_modern_preset(at4) is False


def test_normalize_speaker_guid() -> None:
    assert normalize_speaker_guid("9422A3D9-5E6B-4C63-BC6D-B15FCBD99F09") == "9422a3d95e6b4c63bc6db15fcbd99f09"
    assert normalize_speaker_guid("9422a3d95e6b4c63bc6db15fcbd99f09") == "9422a3d95e6b4c63bc6db15fcbd99f09"
    for bad in ("", "1234", "zzzzzzzz-zzzz-zzzz-zzzz-zzzzzzzzzzzz", "9422a3d95e6b4c63bc6db15fcbd99f0"):
        with pytest.raises(CodecError):
            normalize_speaker_guid(bad)


def test_canonical_order_and_typo_preservation() -> None:
    root = parse_at5p_xml(make_synthetic_at5p_v2())
    # Reverse children intentionally, then re-serialize canonically
    children = list(root)
    for c in children:
        root.remove(c)
    for c in reversed(children):
        root.append(c)

    out = serialize_at5p_xml(root, canonical_order=True)
    re_root = ET.fromstring(out)
    assert [c.tag for c in re_root] == list(AT5_ROOT_CHILD_TAGS)
    # IK literal typos preserved verbatim
    assert "PealReduction" in out
    assert "NoteReferemce" in out


def test_write_at5p_atomic(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "Tone.at5p"
    xml_v2 = make_synthetic_at5p_v2(description="Atomic test")
    write_at5p_atomic(target, xml_v2)
    assert target.read_text(encoding="utf-8") == xml_v2
    # No stray .tmp files left behind
    assert list(target.parent.glob("*.tmp")) == []
