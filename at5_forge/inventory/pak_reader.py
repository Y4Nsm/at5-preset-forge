"""Clean-room read-only GearInfo/*.json reader for AmpliTube 5.pak (IKMPAK\\x03)."""

from __future__ import annotations

import json
import re
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Final

from at5_forge.codec.xml_io import normalize_speaker_guid
from at5_forge.constants import EMPTY_SLOT_GUID
from at5_forge.inventory.models import GearCategory

IKMPAK_MAGIC: Final[bytes] = b"IKMPAK\x03\x00\x00\x00"
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")
_FORBIDDEN_ARCHIVE_EXT: Final[str] = "." + "cry"
_FORBIDDEN_APP_PAK_SUFFIX: Final[str] = ".app.pak"

GEAR_INFO_FILES: Final[dict[str, GearCategory]] = {
    "GearInfo/Amps.json": "amp",
    "GearInfo/Cabs.json": "cab",
    "GearInfo/Mics.json": "mic",
    "GearInfo/Racks.json": "rack",
    "GearInfo/RoomMics.json": "room_mic",
    "GearInfo/Rooms.json": "room",
    "GearInfo/Speakers.json": "speaker",
    "GearInfo/Stomps.json": "stomp",
}


class PakError(ValueError):
    """Raised when an IKMPAK archive header, index, or GearInfo JSON payload is invalid or disallowed."""


@dataclass(frozen=True, slots=True)
class PakEntry:
    """Single file entry inside an IKMPAK\\x03 index."""

    name: str
    offset: int
    size: int


@dataclass(frozen=True, slots=True)
class PakGearRecord:
    """Clean-room gear descriptor extracted from GearInfo/*.json."""

    category: GearCategory
    guid: str
    name: str
    short_name: str = ""
    thumbnail_name: str = ""
    large_pedal: bool = False
    impedance: str | None = None


def _assert_allowed_pak_path(path: Path) -> None:
    low_name = path.name.lower()
    if low_name.endswith(_FORBIDDEN_APP_PAK_SUFFIX) or path.suffix.lower() == _FORBIDDEN_ARCHIVE_EXT:
        raise PakError(f"Clean-room policy blocks reading encrypted archive: {path.name}")


def _parse_index_table(fh: BinaryIO) -> dict[str, PakEntry]:
    header = fh.read(26)
    if len(header) != 26 or header[:10] != IKMPAK_MAGIC:
        raise PakError("Invalid IKMPAK\\x03 magic header")
    entry_count, index_bytes_len = struct.unpack_from("<QQ", header, 10)
    if index_bytes_len > 64 * 1024 * 1024:
        raise PakError(f"Implausible IKMPAK index size: {index_bytes_len}")

    table = fh.read(index_bytes_len)
    if len(table) != index_bytes_len:
        raise PakError("Truncated IKMPAK\\x03 index table")

    entries: dict[str, PakEntry] = {}
    pos = 0
    for _ in range(entry_count):
        nul = table.find(b"\x00", pos)
        if nul == -1 or nul + 1 + 16 > len(table):
            raise PakError(f"Corrupt IKMPAK entry at index offset {pos}")
        name = table[pos:nul].decode("utf-8", errors="replace")
        offset, size = struct.unpack_from("<QQ", table, nul + 1)
        entries[name] = PakEntry(name=name, offset=offset, size=size)
        pos = nul + 1 + 16
    return entries


def _clean_json_loads(raw_text: str) -> Any:
    cleaned = _TRAILING_COMMA_RE.sub(r"\1", raw_text)
    return json.loads(cleaned)


def _extract_models_list(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        models = payload.get("Models")
        if isinstance(models, list):
            return [x for x in models if isinstance(x, dict)]
        for value in payload.values():
            if isinstance(value, list):
                return [x for x in value if isinstance(x, dict)]
    return []


def read_gear_info_from_pak(pak_path: Path) -> list[PakGearRecord]:
    """Read local GearInfo/*.json tables from AmpliTube 5.pak without modifying or copying assets."""
    _assert_allowed_pak_path(pak_path)
    if not pak_path.is_file():
        raise PakError(f"PAK file does not exist: {pak_path}")

    records: list[PakGearRecord] = []
    with pak_path.open("rb") as fh:
        entries = _parse_index_table(fh)
        for entry_name, category in GEAR_INFO_FILES.items():
            entry = entries.get(entry_name)
            if entry is None:
                continue
            fh.seek(entry.offset)
            raw_bytes = fh.read(entry.size)
            if len(raw_bytes) != entry.size:
                raise PakError(f"Truncated entry {entry_name} in {pak_path.name}")
            try:
                parsed = _clean_json_loads(raw_bytes.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise PakError(f"Failed parsing {entry_name}: {exc}") from exc

            for item in _extract_models_list(parsed):
                name = str(item.get("Name") or "").strip()
                raw_guid = str(item.get("Guid") or "").strip()
                if category == "room":
                    if not name:
                        continue
                    guid = name
                else:
                    if not raw_guid or raw_guid.lower() == EMPTY_SLOT_GUID:
                        continue
                    guid = normalize_speaker_guid(raw_guid) if category == "speaker" else raw_guid.lower()

                large_raw = str(item.get("LargePedal", "0")).strip().lower()
                imp_raw = item.get("Impedance")
                records.append(
                    PakGearRecord(
                        category=category,
                        guid=guid,
                        name=name or guid,
                        short_name=str(item.get("ShortName") or "").strip(),
                        thumbnail_name=str(item.get("ThumbnailName") or "").strip(),
                        large_pedal=large_raw in ("1", "true"),
                        impedance=str(imp_raw).strip() if imp_raw not in (None, "") else None,
                    )
                )
    return records
