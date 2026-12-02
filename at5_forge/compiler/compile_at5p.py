"""Deterministic Version='2' .at5p XML compiler from validated PresetBlueprint."""

from __future__ import annotations

import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

from at5_forge.codec.xml_io import normalize_speaker_guid, serialize_at5p_xml, write_at5p_atomic
from at5_forge.constants import (
    AT5_ROOT_CHILD_TAGS,
    CONTAINER_SLOT_COUNTS,
    EMPTY_SLOT_GUID,
    PRESET_FORMAT,
    PRESET_SCHEMA_VERSION,
    STUDIO_V2_ATTRS,
)
from at5_forge.inventory.models import GearCategory, InventoryDocument
from at5_forge.ir.blueprint import MicSpec, ParamScalar, PresetBlueprint, SlotSpec
from at5_forge.ir.validator import validate_blueprint


class CompileError(ValueError):
    """Raised when a PresetBlueprint fails validation or cannot compile to Version='2' XML."""


def _fmt_scalar(value: ParamScalar) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def _resolve_item(
    inventory: InventoryDocument,
    identifier: str,
    categories: tuple[GearCategory, ...],
    guid_override: str | None = None,
) -> tuple[str, str]:
    """Return (guid, display_name) for a gear slug/name or guid_override."""
    if guid_override:
        return guid_override.strip().lower(), identifier
    direct = inventory.items.get(identifier)
    if direct is not None and direct.category in categories:
        return direct.guid, direct.display_name
    low = identifier.strip().lower()
    for item in inventory.items.values():
        if item.category in categories and item.display_name.lower() == low:
            return item.guid, item.display_name
    raise CompileError(f"Cannot resolve {identifier!r} in categories {categories}")


def _build_container(
    tag: str,
    slots: list[SlotSpec],
    inventory: InventoryDocument,
    categories: tuple[GearCategory, ...],
    *,
    bypass_container: bool = False,
) -> ET.Element:
    capacity = CONTAINER_SLOT_COUNTS[tag]
    if len(slots) > capacity:
        raise CompileError(f"Container {tag} supports at most {capacity} slots, got {len(slots)}")
    attrs: dict[str, str] = {
        "Bypass": "1" if bypass_container else "0",
        "Mute": "0",
        "OutputVolume": "1",
    }
    for i in range(capacity):
        if i < len(slots):
            guid, _ = _resolve_item(inventory, slots[i].model, categories, slots[i].guid_override)
            attrs[f"Stomp{i}"] = guid
        else:
            attrs[f"Stomp{i}"] = EMPTY_SLOT_GUID

    el = ET.Element(tag, attrs)
    for i in range(capacity):
        slot_attrs: dict[str, str] = {}
        if i < len(slots):
            slot = slots[i]
            slot_attrs["Bypass"] = "1" if slot.bypass else "0"
            for pk, pv in slot.params.items():
                slot_attrs[pk] = _fmt_scalar(pv)
        ET.SubElement(el, f"Slot{i}", slot_attrs)
    return el


def _build_cab_a(bp: PresetBlueprint, inventory: InventoryDocument) -> ET.Element:
    cab = bp.rig.cab
    cab_guid, _ = _resolve_item(inventory, cab.model, ("cab",), cab.guid_override)
    if len(cab.speakers) == 4:
        spk_raw = [_resolve_item(inventory, s, ("speaker",))[0] for s in cab.speakers]
    elif len(cab.speakers) == 2:
        s0 = _resolve_item(inventory, cab.speakers[0], ("speaker",))[0]
        s1 = _resolve_item(inventory, cab.speakers[1], ("speaker",))[0]
        spk_raw = [s0, s0, s1, s1]
    elif len(cab.speakers) == 1:
        single = _resolve_item(inventory, cab.speakers[0], ("speaker",))[0]
        spk_raw = [single, single, single, single]
    else:
        empty_spk = EMPTY_SLOT_GUID.replace("-", "")
        spk_raw = [empty_spk, empty_spk, empty_spk, empty_spk]
    speakers = [normalize_speaker_guid(s) for s in spk_raw]

    cab_a = ET.Element(
        "CabA",
        {
            "Bypass": "1" if cab.bypass else "0",
            "Mute": "0",
            "CabModel": cab_guid,
            "SpeakerModel0": speakers[0],
            "SpeakerModel1": speakers[1],
            "SpeakerModel2": speakers[2],
            "SpeakerModel3": speakers[3],
            "IRDecimation": "1" if cab.ir_decimation else "0",
        },
    )

    mic0 = cab.mic_0
    mic0_guid, _ = _resolve_item(inventory, mic0.model, ("mic",), mic0.guid_override)
    mic1: MicSpec | None = cab.mic_1
    mic1_guid = _resolve_item(inventory, mic1.model, ("mic",), mic1.guid_override)[0] if mic1 is not None else mic0_guid
    room_name = _resolve_item(inventory, cab.room.room, ("room",))[1] if cab.room is not None else "Mid Studio"
    room_mic_name = (
        _resolve_item(inventory, cab.room.room_mic, ("room_mic",))[1] if cab.room is not None else "Condenser 87"
    )

    ET.SubElement(
        cab_a,
        "Cab",
        {
            "HighLevel": "0.77",
            "RoomType": room_name,
            "RoomMicType": room_mic_name,
            "Mic0Model": mic0_guid,
            "Mic1Model": mic1_guid,
            "Mic0Angle": str(mic0.angle),
            "Mic1Angle": str(mic1.angle if mic1 is not None else 0),
            "Mic0XAxis": _fmt_scalar(mic0.x_axis),
            "Mic1XAxis": _fmt_scalar(mic1.x_axis if mic1 is not None else 0.0),
            "Mic0YAxis": _fmt_scalar(mic0.y_axis),
            "Mic1YAxis": _fmt_scalar(mic1.y_axis if mic1 is not None else 0.0),
            "Mic0Distance": _fmt_scalar(mic0.distance),
            "Mic1Distance": _fmt_scalar(mic1.distance if mic1 is not None else 0.0),
            "Mic0Speaker": str(mic0.speaker_index),
            "Mic1Speaker": str(mic1.speaker_index if mic1 is not None else 1),
            "GUILoadComplete": "0",
        },
    )
    return cab_a


def _build_studio_v2(bp: PresetBlueprint) -> ET.Element:
    rig = bp.rig
    cab = rig.cab
    attrs: dict[str, str] = {k: "0" for k in STUDIO_V2_ATTRS}
    attrs["Bypass"] = "0"
    attrs["Mute"] = "0"
    attrs["OutputVolume"] = "1"
    attrs["OutputPan"] = _fmt_scalar(rig.studio_output_pan)
    attrs["DI_Level"] = _fmt_scalar(rig.di_level_db)
    attrs["DI_Pan"] = "0.5"
    attrs["DI_Mute"] = "1" if rig.di_mute else "0"

    mic0 = cab.mic_0
    attrs["Cab1_Mic1_Level"] = _fmt_scalar(mic0.level_db)
    attrs["Cab1_Mic1_Pan"] = _fmt_scalar(mic0.pan)
    attrs["Cab1_Mic1_Mute"] = "0" if (mic0.enabled and not mic0.mute) else "1"
    attrs["Cab1_Mic1_Solo"] = "1" if mic0.solo else "0"
    attrs["Cab1_Mic1_Phase"] = "1" if mic0.phase_invert else "0"

    mic1 = cab.mic_1
    if mic1 is not None:
        attrs["Cab1_Mic2_Level"] = _fmt_scalar(mic1.level_db)
        attrs["Cab1_Mic2_Pan"] = _fmt_scalar(mic1.pan)
        attrs["Cab1_Mic2_Mute"] = "0" if (mic1.enabled and not mic1.mute) else "1"
        attrs["Cab1_Mic2_Solo"] = "1" if mic1.solo else "0"
        attrs["Cab1_Mic2_Phase"] = "1" if mic1.phase_invert else "0"
    else:
        attrs["Cab1_Mic2_Mute"] = "1"

    if cab.room is not None:
        attrs["Cab1_Room_Level"] = _fmt_scalar(cab.room.level_db)
        attrs["Cab1_Room_Width"] = _fmt_scalar(cab.room.width)
        attrs["Cab1_Room_Mute"] = "1" if cab.room.mute else "0"
        attrs["Cab1_Room_Solo"] = "1" if cab.room.solo else "0"
        attrs["Cab1_Room_Phase"] = "1" if cab.room.phase_invert else "0"
    else:
        attrs["Cab1_Room_Width"] = "50"
        attrs["Cab1_Room_Mute"] = "1"

    attrs["Cab1_Bus_Level"] = _fmt_scalar(cab.bus_level_db)
    attrs["Cab1_Bus_Pan"] = _fmt_scalar(cab.bus_pan)
    attrs["Cab1_Bus_Mute"] = "0"

    for inactive_cab in ("Cab2", "Cab3"):
        attrs[f"{inactive_cab}_Mic1_Mute"] = "1"
        attrs[f"{inactive_cab}_Mic2_Mute"] = "1"
        attrs[f"{inactive_cab}_Room_Width"] = "50"
        attrs[f"{inactive_cab}_Room_Mute"] = "1"
        attrs[f"{inactive_cab}_Bus_Pan"] = "0.5"
        attrs[f"{inactive_cab}_Bus_Mute"] = "1"

    for cab_prefix in ("Cab1", "Cab2", "Cab3"):
        attrs[f"{cab_prefix}_Leslie_Horn_Width"] = "50"
        attrs[f"{cab_prefix}_Leslie_Horn_Mute"] = "1"
        attrs[f"{cab_prefix}_Leslie_Drum_Width"] = "50"
        attrs[f"{cab_prefix}_Leslie_Drum_Mute"] = "1"

    return ET.Element("Studio", attrs)


def compile_blueprint_to_xml(
    bp: PresetBlueprint,
    inventory: InventoryDocument,
    *,
    preset_guid: str | None = None,
    allow_unlicensed: bool = False,
) -> str:
    """Validate and compile a PresetBlueprint into deterministic Version='2' .at5p XML."""
    validation = validate_blueprint(bp, inventory, allow_unlicensed=allow_unlicensed)
    if not validation.ok:
        summary = "; ".join(f"{err.path}: {err.message}" for err in validation.errors[:5])
        raise CompileError(f"Blueprint validation failed: {summary}")

    rig = bp.rig
    guid_str = (preset_guid or str(uuid.uuid4())).lower()
    root = ET.Element(
        "Preset",
        {
            "Version": PRESET_SCHEMA_VERSION,
            "Format": PRESET_FORMAT,
            "GUID": guid_str,
            "PresetBPM": _fmt_scalar(bp.meta.bpm),
            "ProgramChange": "-1",
        },
    )

    amp_guid, _ = _resolve_item(inventory, rig.amp.model, ("amp",), rig.amp.guid_override)

    for tag in AT5_ROOT_CHILD_TAGS:
        if tag == "Chain":
            ET.SubElement(root, "Chain", {"Preset": "Chain11", "DIBeforeAmp": "0"})
        elif tag == "Input":
            ET.SubElement(root, "Input", {"Input": _fmt_scalar(rig.input_gain)})
        elif tag == "Tuner":
            tu = ET.SubElement(root, "Tuner", {"Bypass": "1", "Mute": "0", "OutputVolume": "1", "TunerType": EMPTY_SLOT_GUID})
            ET.SubElement(tu, "Tuner", {"Reference": "440", "NoteReferemce": "A", "Transpose": "0", "Temperament": "Equal"})
        elif tag == "StompA1":
            root.append(_build_container(tag, rig.stomp_pre, inventory, ("stomp",)))
        elif tag == "StompA2":
            root.append(_build_container(tag, rig.stomp_pre_2, inventory, ("stomp",)))
        elif tag in ("StompStereo", "StompB1", "StompB2", "StompB3"):
            root.append(_build_container(tag, [], inventory, ("stomp",), bypass_container=True))
        elif tag == "AmpA":
            amp_el = ET.SubElement(
                root,
                "AmpA",
                {
                    "Bypass": "1" if rig.amp.bypass else "0",
                    "Mute": "0",
                    "OutputVolume": _fmt_scalar(rig.amp.output_volume),
                    "Model": amp_guid,
                },
            )
            ET.SubElement(amp_el, "Amp", {pk: _fmt_scalar(pv) for pk, pv in rig.amp.params.items()})
        elif tag in ("AmpB", "AmpC"):
            amp_in = ET.SubElement(root, tag, {"Bypass": "1", "Mute": "1", "OutputVolume": "0", "Model": amp_guid})
            ET.SubElement(amp_in, "Amp")
        elif tag == "LoopFxA":
            root.append(_build_container(tag, rig.loop_fx, inventory, ("loop_fx", "stomp", "rack")))
        elif tag in ("LoopFxB", "LoopFxC"):
            root.append(_build_container(tag, [], inventory, ("loop_fx", "stomp", "rack"), bypass_container=True))
        elif tag == "CabA":
            root.append(_build_cab_a(bp, inventory))
        elif tag in ("CabB", "CabC"):
            cab_in = _build_cab_a(bp, inventory)
            cab_in.tag = tag
            cab_in.set("Bypass", "1")
            cab_in.set("Mute", "1")
            root.append(cab_in)
        elif tag == "Studio":
            root.append(_build_studio_v2(bp))
        elif tag == "RackA":
            root.append(_build_container(tag, rig.rack_post, inventory, ("rack", "stomp")))
        elif tag in ("RackB", "RackC", "RackDI"):
            root.append(_build_container(tag, [], inventory, ("rack", "stomp"), bypass_container=True))
        elif tag == "RackMaster":
            root.append(_build_container(tag, rig.rack_master, inventory, ("rack", "stomp")))
        elif tag == "Output":
            ET.SubElement(root, "Output", {"Output": _fmt_scalar(rig.output_level)})
        elif tag == "MidiAssignments":
            ET.SubElement(root, "MidiAssignments")
        elif tag == "MetaInfo":
            ET.SubElement(
                root,
                "MetaInfo",
                {
                    "Description": bp.meta.description,
                    "Style": bp.meta.style,
                    "SoundCharacter": bp.meta.sound_character,
                    "Instrument": bp.meta.instrument,
                    "Body": bp.meta.body,
                    "PickUpPosition": bp.meta.pickup_position,
                    "Artist": bp.meta.artist,
                    "Band": bp.meta.band,
                    "Song": bp.meta.song,
                    "SongStructureElement": bp.meta.song_structure_element,
                    "KeyWords": bp.meta.keywords,
                    "Type": "Electric Guitar",
                },
            )

    return serialize_at5p_xml(root, canonical_order=True)


def compile_blueprint_to_file(
    bp: PresetBlueprint,
    inventory: InventoryDocument,
    out_path: Path,
    *,
    preset_guid: str | None = None,
    allow_unlicensed: bool = False,
) -> Path:
    """Compile a PresetBlueprint and write the Version='2' .at5p file atomically."""
    xml_text = compile_blueprint_to_xml(
        bp,
        inventory,
        preset_guid=preset_guid,
        allow_unlicensed=allow_unlicensed,
    )
    write_at5p_atomic(out_path, xml_text)
    return out_path
