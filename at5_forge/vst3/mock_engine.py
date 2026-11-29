"""Deterministic synthetic guitar-amp engine implementing the VST3 worker interface for CI."""

from __future__ import annotations

import struct
import xml.etree.ElementTree as ET

import numpy as np
from scipy import signal

from at5_forge.codec.juce_b64 import VAR_MARKER_BOOL_FALSE, VAR_MARKER_STRING, ValueTreeNode, juce_b64_encode
from at5_forge.codec.raw_state import parse_raw_state
from at5_forge.constants import AT5_ROOT_CHILD_TAGS, EMPTY_SLOT_GUID, REPORTED_LATENCY_SAMPLES, STUDIO_V2_ATTRS


def _build_default_mock_raw_state() -> bytes:
    """Build a valid minimal 6-layer raw_state blob with <Program><Settings/><Automation/>."""
    spk_empty = EMPTY_SLOT_GUID.replace("-", "")
    prog = ET.Element("Program", {"Version": "2", "Format": "at5p", "GUID": EMPTY_SLOT_GUID, "PresetBPM": "120", "ProgramChange": "-1", "PresetName": "MockDefault", "PresetPath": ""})
    for tag in AT5_ROOT_CHILD_TAGS:
        if tag == "Chain":
            ET.SubElement(prog, "Chain", {"Preset": "Chain11", "DIBeforeAmp": "0"})
        elif tag == "Input":
            ET.SubElement(prog, "Input", {"Input": "1"})
        elif tag == "AmpA":
            amp = ET.SubElement(prog, "AmpA", {"Bypass": "0", "Mute": "0", "OutputVolume": "1", "Model": EMPTY_SLOT_GUID})
            ET.SubElement(amp, "Amp", {"PreAmp": "4.0", "Bass": "5.0", "Middle": "5.0", "Treble": "5.0", "Master": "5.0"})
        elif tag == "CabA":
            cab = ET.SubElement(prog, "CabA", {"Bypass": "0", "Mute": "0", "CabModel": EMPTY_SLOT_GUID, "SpeakerModel0": spk_empty, "SpeakerModel1": spk_empty, "SpeakerModel2": spk_empty, "SpeakerModel3": spk_empty, "IRDecimation": "1"})
            ET.SubElement(cab, "Cab", {"Mic0Model": EMPTY_SLOT_GUID, "Mic1Model": EMPTY_SLOT_GUID, "Mic0XAxis": "0", "Mic0YAxis": "0", "Mic0Distance": "0", "Mic1Distance": "0", "Mic1Phase": "0"})
        elif tag == "Studio":
            st = {k: "0" for k in STUDIO_V2_ATTRS}
            st.update({"OutputVolume": "1", "OutputPan": "0.5", "DI_Pan": "0.5", "DI_Mute": "1", "Cab1_Mic2_Mute": "1", "Cab1_Room_Mute": "1", "Cab1_Bus_Pan": "0.5"})
            ET.SubElement(prog, "Studio", st)
        elif tag == "StompA1":
            st_el = ET.SubElement(prog, "StompA1", {"Bypass": "0", "Mute": "0", "OutputVolume": "1", **{f"Stomp{i}": EMPTY_SLOT_GUID for i in range(6)}})
            for i in range(6):
                ET.SubElement(st_el, f"Slot{i}")
        elif tag == "Output":
            ET.SubElement(prog, "Output", {"Output": "1"})
        else:
            ET.SubElement(prog, tag)
    ET.SubElement(prog, "Settings", {"AmpOversampling": "1", "HighResolution": "1", "AmpReverbQuality": "Real", "RoomQuality": "Real", "CabResolution": "High", "CabinetGlobalBypass": "0", "BPMSource": "Global"})
    ET.SubElement(prog, "Automation", {"Slots": "16"})
    prog_xml = '<?xml version="1.0" encoding="UTF-8"?>\n\n' + ET.tostring(prog, encoding="unicode")

    vt = ValueTreeNode(tag="State", props=[("PresetData", bytes([VAR_MARKER_STRING]) + prog_xml.encode("utf-8") + b"\x00")])
    priv = ValueTreeNode(tag="JUCEPrivateData", props=[("Bypass", bytes([VAR_MARKER_BOOL_FALSE]))]).serialize()
    trailer = (b"\x00" * 8) + priv + struct.pack("<Q", len(priv)) + b"JUCEPrivateData"
    hdr = bytearray(176)
    hdr[0:8] = b"VstW\x00\x00\x00\x08"
    hdr[8:12] = struct.pack(">I", 1)
    hdr[16:20] = b"CcnK"
    hdr[24:28] = b"FBCh"
    hdr[28:32] = struct.pack(">I", 2)
    hdr[32:40] = b"Atb5\x00\x05\x00\x01"
    inner = bytearray(bytes(hdr) + vt.serialize() + trailer)
    struct.pack_into(">I", inner, 20, len(inner) - 24)
    struct.pack_into(">I", inner, 172, len(inner) - 176)
    outer = f'<?xml version="1.0" encoding="UTF-8"?>\n\n<VST3PluginState><IComponent>{juce_b64_encode(bytes(inner))}</IComponent></VST3PluginState>'.encode()
    return b"VC2!" + struct.pack("<I", len(outer)) + outer + b"\x00"


class MockPluginEngine:
    """Deterministic DSP amp+cab simulator for CI offline validation of daemon/DSP/calibrator."""

    reported_latency_samples: int = REPORTED_LATENCY_SAMPLES

    def __init__(self) -> None:
        self._raw_state: bytes = _build_default_mock_raw_state()
        self._sample_cursor: int = 0
        self._rng = np.random.default_rng(1337)

    @property
    def raw_state(self) -> bytes:
        return self._raw_state

    @raw_state.setter
    def raw_state(self, value: bytes) -> None:
        _ = parse_raw_state(value)
        self._raw_state = bytes(value)

    def reset(self) -> None:
        self._sample_cursor = 0

    def __call__(self, audio: np.ndarray, sample_rate: int, reset: bool = False) -> np.ndarray:
        if reset:
            self.reset()
        arr = np.asarray(audio, dtype=np.float32)
        if arr.ndim == 1:
            mono = arr.astype(np.float64)
            out_shape_1d = True
        else:
            mono = np.mean(arr, axis=0, dtype=np.float64)
            out_shape_1d = False

        env = parse_raw_state(self._raw_state)
        root = ET.fromstring(env.preset_data)
        if env.bypass:
            delayed = np.pad(mono, (self.reported_latency_samples, 0))[: len(mono)]
            return delayed.astype(np.float32) if out_shape_1d else np.stack([delayed, delayed], axis=0).astype(np.float32)

        in_el = root.find("Input")
        in_gain = float(in_el.attrib.get("Input", "1")) if in_el is not None else 1.0
        x = mono * in_gain

        # Optional Noise Gate in StompA1 (triggers Gate-Cliff when Threshold is aggressive)
        stomp_a1 = root.find("StompA1")
        if stomp_a1 is not None and stomp_a1.attrib.get("Bypass", "0") != "1":
            for slot in stomp_a1:
                if slot.attrib.get("Bypass", "0") == "1":
                    continue
                if "Threshold" in slot.attrib:
                    th = float(slot.attrib["Threshold"])
                    lin_th = 10.0 ** (th / 20.0) if th < 0.0 else th
                    win = max(1, int(0.008 * sample_rate))
                    env_sig = np.convolve(np.abs(x), np.ones(win) / win, mode="same")
                    x = np.where(env_sig >= lin_th, x, x * 0.002)
                if "Drive" in slot.attrib:
                    drive = 1.0 + 0.35 * float(slot.attrib["Drive"])
                    x = np.tanh(x * drive) * 0.85

        # Amp stage (asymmetric tube tanh)
        amp_a = root.find("AmpA")
        if amp_a is not None and amp_a.attrib.get("Bypass", "0") != "1":
            amp_in = amp_a.find("Amp")
            attrs = amp_in.attrib if amp_in is not None else {}
            gain_val = 4.0
            for gk in ("PreAmp_JCM800AT4", "PreAmp", "Gain"):
                if gk in attrs:
                    gain_val = float(attrs[gk])
                    break
            drive = 1.0 + 0.6 * gain_val
            x = np.tanh(x * drive + 0.14 * (x * drive) ** 2) * 0.65

        # Speaker Cab 4th-order Butterworth bandpass (bypassed -> ultrasonic_air alert!)
        cab_a = root.find("CabA")
        cab_bypassed = cab_a is not None and cab_a.attrib.get("Bypass", "0") == "1"
        if not cab_bypassed:
            nyq = 0.5 * sample_rate
            lo = max(20.0 / nyq, 0.001)
            hi = min(4800.0 / nyq, 0.95)
            sos = signal.butter(4, [lo, hi], btype="bandpass", output="sos")
            x = signal.sosfilt(sos, x) * 0.5

        # Optional dual-mic comb-filter simulation
        studio = root.find("Studio")
        if not cab_bypassed and cab_a is not None and studio is not None and studio.attrib.get("Cab1_Mic2_Mute", "1") == "0":
            cab_in = cab_a.find("Cab")
            d1 = float(cab_in.attrib.get("Mic1Distance", "0")) if cab_in is not None else 0.0
            delay_samp = max(1, int(round(d1 * 24.0)))
            sign = -1.0 if studio.attrib.get("Cab1_Mic2_Phase", "0") == "1" else 1.0
            shifted = np.pad(x, (delay_samp, 0))[: len(x)]
            x = 0.5 * (x + sign * shifted)

        # Optional Custom Shop demo_hiss simulation via MetaInfo KeyWords="demo_hiss"
        meta = root.find("MetaInfo")
        if meta is not None and "demo_hiss" in meta.attrib.get("KeyWords", "").lower():
            idx = np.arange(len(x)) + self._sample_cursor
            burst_mask = ((idx // int(4.0 * sample_rate)) % 2 == 0) & ((idx % int(4.0 * sample_rate)) < int(0.5 * sample_rate))
            noise = self._rng.standard_normal(len(x)) * (10.0 ** (-18.0 / 20.0))
            x = x + np.where(burst_mask, noise, 0.0)

        self._sample_cursor += len(x)
        delayed = np.pad(x, (self.reported_latency_samples, 0))[: len(x)]
        out_2d = np.stack([delayed, delayed], axis=0).astype(np.float32)
        return out_2d[0] if out_shape_1d else out_2d
