"""Unit tests for clean-room IKMPAK\\x03 GearInfo reader (synthetic archives only)."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from at5_forge.constants import EMPTY_SLOT_GUID
from at5_forge.inventory.pak_reader import IKMPAK_MAGIC, PakError, read_gear_info_from_pak
from tests.conftest import (
    FAKE_GUID_AMP,
    FAKE_GUID_CAB,
    FAKE_GUID_MIC0,
    FAKE_GUID_RACK,
    FAKE_GUID_SPEAKER,
    FAKE_GUID_STOMP,
)


def _build_synthetic_pak(path: Path, files: dict[str, bytes]) -> Path:
    entries_raw: list[tuple[str, bytes]] = list(files.items())
    # Compute index table size
    index_parts = []
    for name, _ in entries_raw:
        index_parts.append(name.encode("utf-8") + b"\x00" + (b"\x00" * 16))
    index_len = sum(len(p) for p in index_parts)
    data_offset = 26 + index_len

    table = bytearray()
    blobs = bytearray()
    cur = data_offset
    for name, payload in entries_raw:
        table.extend(name.encode("utf-8") + b"\x00")
        table.extend(struct.pack("<QQ", cur, len(payload)))
        blobs.extend(payload)
        cur += len(payload)

    header = IKMPAK_MAGIC + struct.pack("<QQ", len(entries_raw), len(table))
    path.write_bytes(header + bytes(table) + bytes(blobs))
    return path


def test_pak_reader_parses_trailing_commas_speakers_and_large_pedal(tmp_path: Path) -> None:
    pak = _build_synthetic_pak(
        tmp_path / "synthetic.pak",
        {
            "GearInfo/Amps.json": f'{{"Models": [{{"Name": "Synth Amp", "ShortName": "S-Amp", "Guid": "{FAKE_GUID_AMP}"}}]}}'.encode(),
            "GearInfo/Cabs.json": f'{{"Models": [{{"Name": "None", "Guid": ""}}, {{"Name": "Synth 4x12", "Guid": "{FAKE_GUID_CAB}"}}]}}'.encode(),
            "GearInfo/Mics.json": f'{{"Models": [{{"Name": "Dynamic 57", "Guid": "{FAKE_GUID_MIC0}",}},],}}'.encode(),
            "GearInfo/Racks.json": f'{{"Models": [{{"Name": "Synth Limiter", "Guid": "{FAKE_GUID_RACK}", "LargePedal": "0"}}]}}'.encode(),
            "GearInfo/Rooms.json": b'{"Models": [{"Name": "Mid Studio", "ShortName": "Mid S",},]}',
            "GearInfo/Speakers.json": f'{{"Models": [{{"Name": "Brit Green 25", "Guid": "{FAKE_GUID_SPEAKER.upper()}", "Impedance": "16 ohm"}}]}}'.encode(),
            "GearInfo/Stomps.json": (
                f'{{"Models": [{{"Name": "Empty", "Guid": "{EMPTY_SLOT_GUID}"}}, '
                f'{{"Name": "Big Synth", "Guid": "{FAKE_GUID_STOMP}", "LargePedal": "1"}}]}}'
            ).encode(),
        },
    )

    records = read_gear_info_from_pak(pak)
    by_cat = {r.category: r for r in records}
    assert len(records) == 7
    assert by_cat["amp"].name == "Synth Amp"
    assert by_cat["cab"].name == "Synth 4x12"
    assert by_cat["mic"].name == "Dynamic 57"
    assert by_cat["room"].guid == "Mid Studio"
    assert by_cat["speaker"].guid == FAKE_GUID_SPEAKER.replace("-", "")
    assert by_cat["speaker"].impedance == "16 ohm"
    assert by_cat["stomp"].large_pedal is True


def test_pak_reader_rejects_disallowed_archives_and_bad_magic(tmp_path: Path) -> None:
    blocked_app = tmp_path / ("AmpliTube 5" + ".app.pak")
    blocked_app.write_bytes(b"anything")
    with pytest.raises(PakError):
        read_gear_info_from_pak(blocked_app)

    blocked_cry = tmp_path / ("model." + "cry")
    blocked_cry.write_bytes(b"anything")
    with pytest.raises(PakError):
        read_gear_info_from_pak(blocked_cry)

    bad_pak = tmp_path / "bad.pak"
    bad_pak.write_bytes(b"NOTIKMPAK")
    with pytest.raises(PakError):
        read_gear_info_from_pak(bad_pak)
