"""Live authorization canary probing and auto-reflection for local inventory items."""

from __future__ import annotations

import uuid
import xml.etree.ElementTree as ET
from typing import Any

from at5_forge.codec.xml_io import normalize_speaker_guid, serialize_at5p_xml
from at5_forge.constants import (
    AT5_ROOT_CHILD_TAGS,
    CONTAINER_SLOT_COUNTS,
    EMPTY_SLOT_GUID,
    PRESET_FORMAT,
    PRESET_SCHEMA_VERSION,
    STUDIO_V2_ATTRS,
)
from at5_forge.inventory.models import GearCategory, GearItem, InventoryDocument, ParamSpec
from at5_forge.vst3.daemon import DaemonClient


def _empty_container(tag: str, slot0_guid: str = EMPTY_SLOT_GUID, *, bypassed: bool = True) -> ET.Element:
    cap = CONTAINER_SLOT_COUNTS[tag]
    attrs: dict[str, str] = {"Bypass": "1" if bypassed else "0", "Mute": "0", "OutputVolume": "1"}
    for i in range(cap):
        attrs[f"Stomp{i}"] = slot0_guid if i == 0 else EMPTY_SLOT_GUID
    el = ET.Element(tag, attrs)
    for i in range(cap):
        slot_attrs = {"Bypass": "0"} if (i == 0 and not bypassed and slot0_guid != EMPTY_SLOT_GUID) else {}
        ET.SubElement(el, f"Slot{i}", slot_attrs)
    return el


def build_minimal_probe_xml(item: GearItem) -> str:
    """Build a minimal canonical Version='2' XML isolating one GearItem for canary/reflect."""
    spk_empty = normalize_speaker_guid(EMPTY_SLOT_GUID)
    root = ET.Element(
        "Preset",
        {
            "Version": PRESET_SCHEMA_VERSION,
            "Format": PRESET_FORMAT,
            "GUID": str(uuid.uuid4()),
            "PresetBPM": "120",
            "ProgramChange": "-1",
        },
    )

    cat = item.category
    for tag in AT5_ROOT_CHILD_TAGS:
        if tag == "Chain":
            ET.SubElement(root, "Chain", {"Preset": "Chain11", "DIBeforeAmp": "0"})
        elif tag == "Input":
            ET.SubElement(root, "Input", {"Input": "1"})
        elif tag == "Tuner":
            tu = ET.SubElement(root, "Tuner", {"Bypass": "1", "Mute": "0", "OutputVolume": "1", "TunerType": EMPTY_SLOT_GUID})
            ET.SubElement(tu, "Tuner", {"Reference": "440", "NoteReferemce": "A", "Transpose": "0", "Temperament": "Equal"})
        elif tag == "StompA1":
            root.append(_empty_container(tag, item.guid if cat == "stomp" else EMPTY_SLOT_GUID, bypassed=(cat != "stomp")))
        elif tag in ("StompA2", "StompStereo", "StompB1", "StompB2", "StompB3"):
            root.append(_empty_container(tag))
        elif tag == "AmpA":
            amp_el = ET.SubElement(
                root,
                "AmpA",
                {
                    "Bypass": "0" if cat == "amp" else "1",
                    "Mute": "0",
                    "OutputVolume": "1",
                    "Model": item.guid if cat == "amp" else EMPTY_SLOT_GUID,
                },
            )
            ET.SubElement(amp_el, "Amp")
        elif tag in ("AmpB", "AmpC"):
            el = ET.SubElement(root, tag, {"Bypass": "1", "Mute": "1", "OutputVolume": "0", "Model": EMPTY_SLOT_GUID})
            ET.SubElement(el, "Amp")
        elif tag == "LoopFxA":
            root.append(_empty_container(tag, item.guid if cat == "loop_fx" else EMPTY_SLOT_GUID, bypassed=(cat != "loop_fx")))
        elif tag in ("LoopFxB", "LoopFxC"):
            root.append(_empty_container(tag))
        elif tag == "CabA":
            spk_id = normalize_speaker_guid(item.guid) if cat == "speaker" else spk_empty
            cab_active = cat in ("cab", "speaker", "mic", "room", "room_mic")
            cab_el = ET.SubElement(
                root,
                "CabA",
                {
                    "Bypass": "0" if cab_active else "1",
                    "Mute": "0",
                    "CabModel": item.guid if cat == "cab" else EMPTY_SLOT_GUID,
                    "SpeakerModel0": spk_id,
                    "SpeakerModel1": spk_id,
                    "SpeakerModel2": spk_id,
                    "SpeakerModel3": spk_id,
                    "IRDecimation": "1",
                },
            )
            ET.SubElement(
                cab_el,
                "Cab",
                {
                    **({"Mic0Model": item.guid} if cat == "mic" else {}),
                    **({"RoomType": item.display_name} if cat == "room" else {}),
                    **({"RoomMicType": item.display_name} if cat == "room_mic" else {}),
                },
            )
        elif tag in ("CabB", "CabC"):
            cab_el = ET.SubElement(
                root,
                tag,
                {
                    "Bypass": "1",
                    "Mute": "1",
                    "CabModel": EMPTY_SLOT_GUID,
                    "SpeakerModel0": spk_empty,
                    "SpeakerModel1": spk_empty,
                    "SpeakerModel2": spk_empty,
                    "SpeakerModel3": spk_empty,
                    "IRDecimation": "1",
                },
            )
            ET.SubElement(cab_el, "Cab")
        elif tag == "Studio":
            st = {k: "0" for k in STUDIO_V2_ATTRS}
            room_mute = "0" if cat in ("room", "room_mic") else "1"
            st.update({
                "OutputVolume": "1",
                "OutputPan": "0.5",
                "DI_Pan": "0.5",
                "DI_Mute": "1",
                "Cab1_Mic2_Mute": "1",
                "Cab1_Room_Mute": room_mute,
                "Cab1_Bus_Pan": "0.5",
            })
            ET.SubElement(root, "Studio", st)
        elif tag == "RackA":
            root.append(_empty_container(tag, item.guid if cat == "rack" else EMPTY_SLOT_GUID, bypassed=(cat != "rack")))
        elif tag in ("RackB", "RackC", "RackDI", "RackMaster"):
            root.append(_empty_container(tag))
        elif tag == "Output":
            ET.SubElement(root, "Output", {"Output": "1"})
        elif tag == "MidiAssignments":
            ET.SubElement(root, "MidiAssignments")
        elif tag == "MetaInfo":
            ET.SubElement(
                root,
                "MetaInfo",
                {"Description": "Probe", "KeyWords": item.short_name or item.slug, "Type": "Electric Guitar"},
            )
    return serialize_at5p_xml(root, canonical_order=True)


def _extract_reflected_params(category: GearCategory, reflected: dict[str, Any]) -> dict[str, ParamSpec]:
    raw_attrs: dict[str, Any] = {}
    if category == "amp":
        raw_attrs = dict(reflected.get("AmpA", {}))
    elif category == "cab":
        raw_attrs = dict(reflected.get("CabA", {}))
    elif category == "stomp":
        raw_attrs = dict(reflected.get("StompA1", {}).get("Slot0", {}))
    elif category == "loop_fx":
        raw_attrs = dict(reflected.get("LoopFxA", {}).get("Slot0", {}))
    elif category == "rack":
        raw_attrs = dict(reflected.get("RackA", {}).get("Slot0", {}))

    params: dict[str, ParamSpec] = {}
    for k, val in sorted(raw_attrs.items()):
        if k == "Bypass":
            continue
        sval = str(val)
        try:
            float(sval)
            params[k] = ParamSpec(key=k, value_type="float", default=sval)
        except ValueError:
            params[k] = ParamSpec(key=k, value_type="str", default=sval)
    return params


def probe_inventory_authorization(
    doc: InventoryDocument,
    client: DaemonClient,
    *,
    categories: tuple[GearCategory, ...] = ("amp", "stomp", "cab", "rack", "loop_fx"),
    slugs: list[str] | None = None,
    limit: int | None = None,
    reflect_missing_params: bool = True,
    merge_reflected_params: bool = True,
) -> dict[str, int]:
    """Run canary demo-hiss probes across selected inventory items and update authorized flags."""
    if slugs is not None:
        targets = [doc.items[s] for s in slugs if s in doc.items]
    else:
        targets = [it for _, it in sorted(doc.items.items()) if it.category in categories]
    if limit is not None and limit >= 0:
        targets = targets[:limit]

    probed = 0
    auth_ok = 0
    auth_fail = 0
    errors = 0
    reflected_items = 0

    for item in targets:
        xml_txt = build_minimal_probe_xml(item)
        try:
            res = client.canary(xml_txt, preset_name=f"Probe_{item.slug}")
        except Exception:
            errors += 1
            continue
        if not res.get("ok", False):
            errors += 1
            continue
        is_auth = bool(res.get("authorized", False))
        item.authorized = is_auth
        if "canary_probe" not in item.source_layers:
            item.source_layers.append("canary_probe")
        probed += 1
        if is_auth:
            auth_ok += 1
        else:
            auth_fail += 1

        if reflect_missing_params and is_auth and (not item.params or merge_reflected_params):
            try:
                refl_resp = client.reflect(xml_txt, preset_name=f"Probe_{item.slug}")
            except Exception:
                continue
            if not refl_resp.get("ok", False):
                continue
            mined_params = _extract_reflected_params(item.category, dict(refl_resp.get("reflected", {})))
            if mined_params:
                added = False
                for pk, pspec in mined_params.items():
                    if pk not in item.params:
                        item.params[pk] = pspec
                        added = True
                if added:
                    if "vst3_reflect" not in item.source_layers:
                        item.source_layers.append("vst3_reflect")
                    reflected_items += 1

    return {
        "probed": probed,
        "authorized": auth_ok,
        "unauthorized": auth_fail,
        "errors": errors,
        "reflected_items": reflected_items,
    }
