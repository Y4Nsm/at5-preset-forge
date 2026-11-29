"""Pure synthetic fixtures for offline Milestone 0 tests (zero proprietary data)."""

from __future__ import annotations

import struct
import xml.etree.ElementTree as ET

import pytest

from at5_forge.codec.juce_b64 import (
    VAR_MARKER_BOOL_FALSE,
    VAR_MARKER_STRING,
    ValueTreeNode,
    juce_b64_encode,
)
from at5_forge.constants import (
    AT5_ROOT_CHILD_TAGS,
    CONTAINER_SLOT_COUNTS,
    EMPTY_SLOT_GUID,
    STUDIO_V2_ATTRS,
)

FAKE_GUID_PRESET = "00000000-0000-0000-0000-000000000001"
FAKE_GUID_AMP = "00000000-0000-0000-0000-000000000010"
FAKE_GUID_CAB = "00000000-0000-0000-0000-000000000020"
FAKE_GUID_SPEAKER = "00000000-0000-0000-0000-000000000030"
FAKE_GUID_MIC0 = "00000000-0000-0000-0000-000000000040"
FAKE_GUID_MIC1 = "00000000-0000-0000-0000-000000000041"
FAKE_GUID_STOMP = "00000000-0000-0000-0000-000000000050"
FAKE_GUID_RACK = "00000000-0000-0000-0000-000000000060"
FAKE_GUID_TUNER = "00000000-0000-0000-0000-000000000070"


def make_synthetic_at5p_v2(
    *,
    preset_guid: str = FAKE_GUID_PRESET,
    description: str = "Synthetic v2 test preset",
    with_stomp: bool = True,
) -> str:
    """Build a synthetic 27-tag Version='2' .at5p XML string with fictional GUIDs."""
    root = ET.Element(
        "Preset",
        {
            "Version": "2",
            "Format": "at5p",
            "GUID": preset_guid,
            "PresetBPM": "120",
            "ProgramChange": "-1",
        },
    )
    for tag in AT5_ROOT_CHILD_TAGS:
        if tag == "Chain":
            ET.SubElement(root, "Chain", {"Preset": "Chain11", "DIBeforeAmp": "0"})
        elif tag == "Input":
            ET.SubElement(root, "Input", {"Input": "1"})
        elif tag == "Tuner":
            tu = ET.SubElement(root, "Tuner", {"Bypass": "1", "Mute": "0", "OutputVolume": "1", "TunerType": FAKE_GUID_TUNER})
            ET.SubElement(tu, "Tuner", {"Reference": "440", "NoteReferemce": "A", "Transpose": "0", "Temperament": "Equal"})
        elif tag in CONTAINER_SLOT_COUNTS:
            n_slots = CONTAINER_SLOT_COUNTS[tag]
            attrs = {"Bypass": "0", "Mute": "0", "OutputVolume": "1"}
            for i in range(n_slots):
                if tag == "StompA1" and i == 0 and with_stomp:
                    attrs[f"Stomp{i}"] = FAKE_GUID_STOMP
                elif tag == "RackMaster" and i == 0:
                    attrs[f"Stomp{i}"] = FAKE_GUID_RACK
                else:
                    attrs[f"Stomp{i}"] = EMPTY_SLOT_GUID
            el = ET.SubElement(root, tag, attrs)
            for i in range(n_slots):
                slot_attrs: dict[str, str] = {}
                if tag == "StompA1" and i == 0 and with_stomp:
                    slot_attrs = {"Bypass": "0", "Drive": "5", "Tone": "5", "Level": "5"}
                elif tag == "RackMaster" and i == 0:
                    slot_attrs = {"Bypass": "0", "Output": "30", "PealReduction": "28", "LimitOnOff": "1"}
                ET.SubElement(el, f"Slot{i}", slot_attrs)
        elif tag in ("AmpA", "AmpB", "AmpC"):
            amp = ET.SubElement(root, tag, {"Bypass": "0", "Mute": "0", "OutputVolume": "1", "Model": FAKE_GUID_AMP})
            ET.SubElement(amp, "Amp", {"Gain": "5", "Bass": "5", "Mid": "5", "Treble": "5", "Presence": "5", "Master": "5"})
        elif tag in ("CabA", "CabB", "CabC"):
            spk = FAKE_GUID_SPEAKER.replace("-", "")
            cab_el = ET.SubElement(
                root,
                tag,
                {
                    "Bypass": "0",
                    "Mute": "0",
                    "CabModel": FAKE_GUID_CAB,
                    "SpeakerModel0": spk,
                    "SpeakerModel1": spk,
                    "SpeakerModel2": spk,
                    "SpeakerModel3": spk,
                    "IRDecimation": "1",
                },
            )
            ET.SubElement(
                cab_el,
                "Cab",
                {
                    "HighLevel": "0.77",
                    "RoomType": "Mid Studio",
                    "RoomMicType": "Condenser 87",
                    "Mic0Model": FAKE_GUID_MIC0,
                    "Mic1Model": FAKE_GUID_MIC1,
                    "Mic0Angle": "0",
                    "Mic1Angle": "0",
                    "Mic0XAxis": "0",
                    "Mic1XAxis": "0.2",
                    "Mic0YAxis": "0",
                    "Mic1YAxis": "0",
                    "Mic0Distance": "0",
                    "Mic1Distance": "0.1",
                    "Mic0Speaker": "0",
                    "Mic1Speaker": "1",
                    "GUILoadComplete": "0",
                },
            )
        elif tag == "Studio":
            st_attrs = {k: "0" for k in STUDIO_V2_ATTRS}
            st_attrs["OutputVolume"] = "1"
            st_attrs["OutputPan"] = "0.5"
            st_attrs["DI_Pan"] = "0.5"
            st_attrs["DI_Mute"] = "1"
            for c in ("Cab1", "Cab2", "Cab3"):
                st_attrs[f"{c}_Bus_Pan"] = "0.5"
                st_attrs[f"{c}_Mic2_Mute"] = "1"
                st_attrs[f"{c}_Room_Mute"] = "1"
                st_attrs[f"{c}_Room_Width"] = "50"
            ET.SubElement(root, "Studio", st_attrs)
        elif tag == "Output":
            ET.SubElement(root, "Output", {"Output": "1"})
        elif tag == "MidiAssignments":
            ET.SubElement(root, "MidiAssignments")
        elif tag == "MetaInfo":
            ET.SubElement(root, "MetaInfo", {"Description": description, "SoundCharacter": "Crunch"})
    return '<?xml version="1.0" encoding="UTF-8"?>\n\n' + ET.tostring(root, encoding="unicode")


def make_synthetic_at5p_v1() -> str:
    """Build a synthetic 27-tag Version='1' .at5p XML string."""
    xml_v2 = make_synthetic_at5p_v2()
    root = ET.fromstring(xml_v2)
    root.set("Version", "1")
    chain = root.find("Chain")
    assert chain is not None
    chain.set("MonoChainDualCab", "0")
    studio = root.find("Studio")
    assert studio is not None
    studio.set("MasterLevel", "0")
    return '<?xml version="1.0" encoding="UTF-8"?>\n\n' + ET.tostring(root, encoding="unicode")


def make_synthetic_at4_legacy() -> str:
    """Build a synthetic 16-tag legacy AT4-in-.at5p XML string."""
    root = ET.Element("Preset", {"Version": "1", "Format": "at5p", "GUID": FAKE_GUID_PRESET})
    ET.SubElement(root, "Chain", {"Preset": "0", "StereoInput": "0"})
    ET.SubElement(root, "Input", {"Input": "1"})
    ET.SubElement(root, "StompA", {"Bypass": "0", "Stomp0": EMPTY_SLOT_GUID})
    ET.SubElement(root, "AmpA", {"Bypass": "0", "Model": FAKE_GUID_AMP})
    ET.SubElement(root, "CabA", {"Bypass": "0", "CabModel": FAKE_GUID_CAB, "SpeakerModel0": FAKE_GUID_SPEAKER})
    ET.SubElement(root, "RackA", {"Bypass": "0", "Stomp0": EMPTY_SLOT_GUID})
    ET.SubElement(root, "Output", {"Output": "1"})
    return '<?xml version="1.0" encoding="UTF-8"?>\n\n' + ET.tostring(root, encoding="unicode")


def make_synthetic_raw_state(
    preset_xml: str | None = None,
    *,
    preset_name: str = "SyntheticDefault",
    bypass: bool = False,
) -> bytes:
    """Construct a complete 6-layer synthetic VST3 raw_state binary blob."""
    if preset_xml is None:
        preset_xml = make_synthetic_at5p_v2()
    root = ET.fromstring(preset_xml)
    prog_attrib = dict(root.attrib)
    prog_attrib["PresetName"] = preset_name
    prog_attrib["PresetPath"] = ""
    prog = ET.Element("Program", prog_attrib)
    for child in root:
        prog.append(child)
    ET.SubElement(
        prog,
        "Settings",
        {
            "AmpOversampling": "1",
            "HighResolution": "1",
            "AmpReverbQuality": "Real",
            "RoomQuality": "Real",
            "CabResolution": "High",
            "CabinetGlobalBypass": "0",
            "BPMSource": "Global",
        },
    )
    ET.SubElement(prog, "Automation", {"Slots": "16"})
    prog_xml = '<?xml version="1.0" encoding="UTF-8"?>\n\n' + ET.tostring(prog, encoding="unicode")

    panels_xml = b'<?xml version="1.0" encoding="UTF-8"?> <Panels GearVisibilityMode="0"/>'
    panels_blob = bytes([VAR_MARKER_STRING]) + b"VC2!" + struct.pack("<I", len(panels_xml)) + panels_xml + b"\x00"
    gui_xml = b'<?xml version="1.0" encoding="UTF-8"?> <GuiScale ScaleRatioWidth="1.0" ScaleRatioHeight="1.0"/>'
    gui_blob = bytes([VAR_MARKER_STRING]) + b"VC2!" + struct.pack("<I", len(gui_xml)) + gui_xml + b"\x00"

    state_vt = ValueTreeNode(
        tag="State",
        props=[
            ("PresetData", bytes([VAR_MARKER_STRING]) + prog_xml.encode("utf-8") + b"\x00"),
            ("Panels", panels_blob),
            ("GuiScale", gui_blob),
        ],
    )
    priv_vt = ValueTreeNode(
        tag="JUCEPrivateData",
        props=[("Bypass", bytes([VAR_MARKER_BOOL_FALSE if not bypass else 0x02]))],
    )
    priv_bytes = priv_vt.serialize()
    trailer = (b"\x00" * 8) + priv_bytes + struct.pack("<Q", len(priv_bytes)) + b"JUCEPrivateData"

    header = bytearray(176)
    header[0:8] = b"VstW\x00\x00\x00\x08"
    header[8:12] = struct.pack(">I", 1)
    header[16:20] = b"CcnK"
    header[24:28] = b"FBCh"
    header[28:32] = struct.pack(">I", 2)
    header[32:40] = b"Atb5\x00\x05\x00\x01"

    inner = bytearray(bytes(header) + state_vt.serialize() + trailer)
    struct.pack_into(">I", inner, 20, len(inner) - 24)
    struct.pack_into(">I", inner, 172, len(inner) - 176)

    outer_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n\n'
        f"<VST3PluginState><IComponent>{juce_b64_encode(bytes(inner))}</IComponent></VST3PluginState>"
    )
    outer_bytes = outer_xml.encode("utf-8")
    return b"VC2!" + struct.pack("<I", len(outer_bytes)) + outer_bytes + b"\x00"


@pytest.fixture
def synthetic_raw_state() -> bytes:
    """Provide a fresh synthetic 6-layer raw_state blob."""
    return make_synthetic_raw_state()
