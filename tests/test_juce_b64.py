"""Unit and fuzz tests for JUCE Base64, writeCompressedInt, and ValueTreeNode."""

from __future__ import annotations

import random

import pytest

from at5_forge.codec.juce_b64 import (
    VAR_MARKER_BOOL_FALSE,
    VAR_MARKER_BOOL_TRUE,
    VAR_MARKER_STRING,
    CodecError,
    ValueTreeNode,
    juce_b64_decode,
    juce_b64_encode,
    read_compressed_int,
    write_compressed_int,
)


def test_juce_b64_empty_and_lengths() -> None:
    assert juce_b64_encode(b"") == "0."
    assert juce_b64_decode("0.") == b""
    for length in (1, 2, 3, 4, 5, 17, 255, 256, 1024, 65535, 65536, 70000):
        payload = bytes((i * 37 + 11) & 0xFF for i in range(length))
        encoded = juce_b64_encode(payload)
        assert encoded.startswith(f"{length}.")
        assert "=" not in encoded
        assert juce_b64_decode(encoded) == payload


def test_juce_b64_all_byte_values_and_fuzz() -> None:
    all_bytes = bytes(range(256))
    assert juce_b64_decode(juce_b64_encode(all_bytes)) == all_bytes

    rng = random.Random(20261129)
    for _ in range(50):
        n = rng.randint(0, 4096)
        data = rng.randbytes(n)
        assert juce_b64_decode(juce_b64_encode(data)) == data


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "no_dot_here",
        ".abc",
        "-1.AA",
        "1.A",
        "1.AAA",
        "1.!A",
        "1.+/",
        "1.AE",  # non-zero unused padding bits in second char
    ],
)
def test_juce_b64_rejects_corrupt_inputs(bad: str) -> None:
    with pytest.raises(CodecError):
        juce_b64_decode(bad)


def test_compressed_int_boundaries() -> None:
    cases = [
        (0, b"\x00"),
        (1, b"\x01\x01"),
        (255, b"\x01\xff"),
        (256, b"\x02\x00\x01"),
        (65535, b"\x02\xff\xff"),
        (65536, b"\x03\x00\x00\x01"),
        (72539, bytes.fromhex("035b1b01")),  # Phase 0 empirical byte pattern
        (16777215, b"\x03\xff\xff\xff"),
        (16777216, b"\x04\x00\x00\x00\x01"),
        (0xFFFFFFFF, b"\x04\xff\xff\xff\xff"),
    ]
    for value, expected in cases:
        encoded = write_compressed_int(value)
        assert encoded == expected
        decoded, end = read_compressed_int(encoded + b"\xaa", 0)
        assert decoded == value
        assert end == len(encoded)


def test_compressed_int_invalid_inputs() -> None:
    with pytest.raises(CodecError):
        write_compressed_int(-1)
    with pytest.raises(CodecError):
        write_compressed_int(0x1_0000_0000)
    with pytest.raises(CodecError):
        read_compressed_int(b"", 0)
    with pytest.raises(CodecError):
        read_compressed_int(b"\x05\x01\x02\x03\x04\x05", 0)
    with pytest.raises(CodecError):
        read_compressed_int(b"\x03\x01\x02", 0)


def test_valuetree_roundtrip_over_64kb_and_utf8() -> None:
    big_text = "Café — Crème 日本語 " + ("X" * 70000)
    child = ValueTreeNode(
        tag="Child",
        props=[
            ("FlagTrue", bytes([VAR_MARKER_BOOL_TRUE])),
            ("FlagFalse", bytes([VAR_MARKER_BOOL_FALSE])),
            ("Opaque", b"\x08VC2!\x04\x00\x00\x00test\x00"),
        ],
    )
    root = ValueTreeNode(tag="State", children=[child])
    root.set_string_prop("PresetData", big_text)
    root.set_bool_prop("Bypass", False)

    raw = root.serialize()
    # Verify 3-byte writeCompressedInt prefix for PresetData > 65,535 bytes
    idx = raw.index(b"PresetData\x00") + len(b"PresetData\x00")
    assert raw[idx] == 3
    assert raw[idx + 4] == VAR_MARKER_STRING

    parsed, end_pos = ValueTreeNode.parse(raw, 0)
    assert end_pos == len(raw)
    assert parsed.tag == "State"
    assert parsed.get_string_prop("PresetData") == big_text
    assert parsed.get_bool_prop("Bypass") is False
    assert len(parsed.children) == 1
    assert parsed.children[0].get_bool_prop("FlagTrue") is True
    assert parsed.children[0].get_bool_prop("FlagFalse") is False
    assert parsed.children[0].get_prop_bytes("Opaque") == b"\x08VC2!\x04\x00\x00\x00test\x00"
