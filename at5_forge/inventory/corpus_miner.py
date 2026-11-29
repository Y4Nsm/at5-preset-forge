"""Clean-room miner for user .at5p (27-tag AT5 v1/v2) presets and Presets.db summary."""

from __future__ import annotations

import sqlite3
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from at5_forge.codec.xml_io import (
    CodecError,
    detect_preset_schema_variant,
    normalize_speaker_guid,
    parse_at5p_xml,
)
from at5_forge.constants import CONTAINER_SLOT_COUNTS, EMPTY_SLOT_GUID
from at5_forge.inventory.models import GearCategory, ParamSpec, ParamValueType

_KNOWN_IK_TYPO_ALIASES: Final[dict[str, str]] = {
    "PealReduction": "PeakReduction",
    "NoteReferemce": "NoteReference",
}

_CAB_VIR_META_KEYS: Final[frozenset[str]] = frozenset(
    {
        "HighLevel",
        "RoomType",
        "RoomMicType",
        "RoomMute",
        "RoomSolo",
        "RoomPhase",
        "RoomWidth",
        "RoomPan",
        "RoomLevel",
        "Mic0Model",
        "Mic1Model",
        "Mic0Mute",
        "Mic1Mute",
        "Mic0Solo",
        "Mic1Solo",
        "Mic0Phase",
        "Mic1Phase",
        "Mic0Angle",
        "Mic1Angle",
        "Mic0Pan",
        "Mic1Pan",
        "Mic0Level",
        "Mic1Level",
        "Mic0XAxis",
        "Mic1XAxis",
        "Mic0YAxis",
        "Mic1YAxis",
        "Mic0Distance",
        "Mic1Distance",
        "Mic0Speaker",
        "Mic1Speaker",
        "GUILoadComplete",
    }
)


@dataclass
class _ParamAccumulator:
    key: str
    values: list[str] = field(default_factory=list)
    numeric_vals: list[float] = field(default_factory=list)
    all_int: bool = True
    all_numeric: bool = True

    def add(self, raw_val: str) -> None:
        if len(self.values) < 12 and raw_val not in self.values:
            self.values.append(raw_val)
        try:
            num = float(raw_val)
            self.numeric_vals.append(num)
            if "." in raw_val or "e" in raw_val.lower():
                self.all_int = False
        except ValueError:
            self.all_numeric = False
            self.all_int = False

    def to_spec(self) -> ParamSpec:
        vtype: ParamValueType
        min_v: float | None = None
        max_v: float | None = None
        default_val: str | float | int | None = self.values[0] if self.values else None
        if self.all_numeric and self.numeric_vals:
            min_v = min(self.numeric_vals)
            max_v = max(self.numeric_vals)
            if self.key == "Bypass" and set(self.values) <= {"0", "1"}:
                vtype = "bool"
                default_val = int(float(self.values[0]))
            elif self.all_int:
                vtype = "int"
                default_val = int(float(self.values[0]))
            else:
                vtype = "float"
                default_val = float(self.values[0])
        else:
            vtype = "enum" if len(self.values) > 1 else "str"
        return ParamSpec(
            key=self.key,
            value_type=vtype,
            min_val=min_v,
            max_val=max_v,
            default=default_val,
            observed_values=list(self.values),
            has_typo_alias=_KNOWN_IK_TYPO_ALIASES.get(self.key),
        )


@dataclass
class MinedGear:
    """Aggregated corpus observations for one (category, guid) item."""

    category: GearCategory
    guid: str
    inferred_name: str | None = None
    occurrences: int = 0
    params: dict[str, _ParamAccumulator] = field(default_factory=dict)

    def record_params(self, attrs: dict[str, str], *, skip_keys: frozenset[str] = frozenset()) -> None:
        for k, v in attrs.items():
            if k in skip_keys:
                continue
            acc = self.params.setdefault(k, _ParamAccumulator(key=k))
            acc.add(v)


@dataclass
class CorpusMineResult:
    """Summary and extracted gear items from local .at5p presets."""

    scanned_files: int = 0
    at5_v1_count: int = 0
    at5_v2_count: int = 0
    skipped_at4_legacy: int = 0
    skipped_invalid: int = 0
    db_preset_count: int | None = None
    items: dict[tuple[GearCategory, str], MinedGear] = field(default_factory=dict)


def _infer_amp_name(attrs: dict[str, str]) -> str | None:
    suffixes = {k.rsplit("_", 1)[1] for k in attrs if "_" in k}
    if len(suffixes) == 1:
        suffix = next(iter(suffixes))
        if len(suffix) >= 3:
            return suffix
    return None


def _get_or_create(res: CorpusMineResult, category: GearCategory, guid: str) -> MinedGear:
    key = (category, guid)
    item = res.items.get(key)
    if item is None:
        item = MinedGear(category=category, guid=guid)
        res.items[key] = item
    item.occurrences += 1
    return item


def _container_category(tag: str) -> GearCategory:
    if tag.startswith("Stomp"):
        return "stomp"
    if tag.startswith("LoopFx"):
        return "loop_fx"
    return "rack"


def _mine_preset_root(root: ET.Element, res: CorpusMineResult) -> None:
    for amp_tag in ("AmpA", "AmpB", "AmpC"):
        amp_el = root.find(amp_tag)
        if amp_el is None:
            continue
        guid = amp_el.attrib.get("Model", "").strip().lower()
        if guid and guid != EMPTY_SLOT_GUID:
            item = _get_or_create(res, "amp", guid)
            inner = amp_el.find("Amp")
            if inner is not None:
                item.record_params(dict(inner.attrib))
                if item.inferred_name is None:
                    item.inferred_name = _infer_amp_name(inner.attrib)

    for cab_tag in ("CabA", "CabB", "CabC"):
        cab_el = root.find(cab_tag)
        if cab_el is None:
            continue
        cab_guid = cab_el.attrib.get("CabModel", "").strip().lower()
        if cab_guid and cab_guid != EMPTY_SLOT_GUID:
            _get_or_create(res, "cab", cab_guid)
        for idx in range(4):
            spk_raw = cab_el.attrib.get(f"SpeakerModel{idx}", "").strip()
            if not spk_raw:
                continue
            try:
                spk_guid = normalize_speaker_guid(spk_raw)
            except CodecError:
                continue
            if spk_guid != EMPTY_SLOT_GUID.replace("-", ""):
                _get_or_create(res, "speaker", spk_guid)
        cab_inner = cab_el.find("Cab")
        if cab_inner is not None:
            for mic_attr in ("Mic0Model", "Mic1Model"):
                mic_guid = cab_inner.attrib.get(mic_attr, "").strip().lower()
                if mic_guid and mic_guid != EMPTY_SLOT_GUID:
                    _get_or_create(res, "mic", mic_guid)
            room_type = cab_inner.attrib.get("RoomType", "").strip()
            if room_type:
                room_item = _get_or_create(res, "room", room_type)
                room_item.inferred_name = room_type
            room_mic = cab_inner.attrib.get("RoomMicType", "").strip()
            if room_mic:
                rm_item = _get_or_create(res, "room_mic", room_mic)
                rm_item.inferred_name = room_mic

    for cont_tag, slot_count in CONTAINER_SLOT_COUNTS.items():
        cont_el = root.find(cont_tag)
        if cont_el is None:
            continue
        cat = _container_category(cont_tag)
        for i in range(slot_count):
            guid = cont_el.attrib.get(f"Stomp{i}", "").strip().lower()
            if not guid or guid == EMPTY_SLOT_GUID:
                continue
            item = _get_or_create(res, cat, guid)
            slot_el = cont_el.find(f"Slot{i}")
            if slot_el is not None:
                item.record_params(dict(slot_el.attrib), skip_keys=_CAB_VIR_META_KEYS)


def _read_db_preset_count(db_path: Path | None) -> int | None:
    if db_path is None or not db_path.is_file():
        return None
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            row = con.execute("SELECT COUNT(*) FROM pXcPresets").fetchone()
            return int(row[0]) if row else None
        finally:
            con.close()
    except sqlite3.Error:
        return None


def mine_presets_corpus(presets_dir: Path, presets_db_path: Path | None = None) -> CorpusMineResult:
    """Recursively scan *.at5p files under presets_dir, mining 27-tag AT5 presets."""
    res = CorpusMineResult(db_preset_count=_read_db_preset_count(presets_db_path))
    if not presets_dir.is_dir():
        return res

    for file_path in sorted(presets_dir.rglob("*.at5p")):
        res.scanned_files += 1
        try:
            root = parse_at5p_xml(file_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, CodecError):
            res.skipped_invalid += 1
            continue
        variant = detect_preset_schema_variant(root)
        if variant == "at4_legacy":
            res.skipped_at4_legacy += 1
            continue
        if variant == "at5_v1":
            res.at5_v1_count += 1
        elif variant == "at5_v2":
            res.at5_v2_count += 1
        else:
            res.skipped_invalid += 1
            continue
        _mine_preset_root(root, res)
    return res
