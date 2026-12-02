"""Deterministic synthetic guitar-amp engine implementing the VST3 worker interface for CI."""

from __future__ import annotations

import math
import struct
import xml.etree.ElementTree as ET

import numpy as np
from scipy import signal

from at5_forge.codec.juce_b64 import VAR_MARKER_BOOL_FALSE, VAR_MARKER_STRING, ValueTreeNode, juce_b64_encode
from at5_forge.codec.raw_state import inject_preset_into_raw_state, parse_raw_state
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
            ET.SubElement(amp, "Amp", {"PreAmp": "4.0", "Bass": "5.0", "Middle": "5.0", "Treble": "5.0", "Presence": "5.0", "Master": "5.0"})
        elif tag == "CabA":
            cab = ET.SubElement(prog, "CabA", {"Bypass": "0", "Mute": "0", "CabModel": EMPTY_SLOT_GUID, "SpeakerModel0": spk_empty, "SpeakerModel1": spk_empty, "SpeakerModel2": spk_empty, "SpeakerModel3": spk_empty, "IRDecimation": "1"})
            ET.SubElement(cab, "Cab", {"Mic0Model": EMPTY_SLOT_GUID, "Mic1Model": EMPTY_SLOT_GUID, "Mic0XAxis": "0", "Mic0YAxis": "0", "Mic0Distance": "0", "Mic0Angle": "0", "Mic1Distance": "0", "Mic1Phase": "0"})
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


def _apply_biquad(x: np.ndarray, sr: int, f0: float, q: float, gain_db: float, kind: str) -> np.ndarray:
    if abs(gain_db) < 0.05 or f0 >= 0.48 * sr:
        return x
    a_lin = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * f0 / sr
    cos_w, sin_w = math.cos(w0), math.sin(w0)
    alpha = sin_w / (2.0 * max(q, 0.1))
    if kind == "peaking":
        b0, b1, b2 = 1.0 + alpha * a_lin, -2.0 * cos_w, 1.0 - alpha * a_lin
        a0, a1, a2 = 1.0 + alpha / a_lin, -2.0 * cos_w, 1.0 - alpha / a_lin
    elif kind == "lowshelf":
        s_term = 2.0 * math.sqrt(a_lin) * alpha
        b0 = a_lin * ((a_lin + 1.0) - (a_lin - 1.0) * cos_w + s_term)
        b1 = 2.0 * a_lin * ((a_lin - 1.0) - (a_lin + 1.0) * cos_w)
        b2 = a_lin * ((a_lin + 1.0) - (a_lin - 1.0) * cos_w - s_term)
        a0 = (a_lin + 1.0) + (a_lin - 1.0) * cos_w + s_term
        a1 = -2.0 * ((a_lin - 1.0) + (a_lin + 1.0) * cos_w)
        a2 = (a_lin + 1.0) + (a_lin - 1.0) * cos_w - s_term
    else:  # highshelf
        s_term = 2.0 * math.sqrt(a_lin) * alpha
        b0 = a_lin * ((a_lin + 1.0) + (a_lin - 1.0) * cos_w + s_term)
        b1 = -2.0 * a_lin * ((a_lin - 1.0) + (a_lin + 1.0) * cos_w)
        b2 = a_lin * ((a_lin + 1.0) + (a_lin - 1.0) * cos_w - s_term)
        a0 = (a_lin + 1.0) - (a_lin - 1.0) * cos_w + s_term
        a1 = 2.0 * ((a_lin - 1.0) - (a_lin + 1.0) * cos_w)
        a2 = (a_lin + 1.0) - (a_lin - 1.0) * cos_w - s_term
    return np.asarray(signal.lfilter([b0 / a0, b1 / a0, b2 / a0], [1.0, a1 / a0, a2 / a0], x), dtype=np.float64)


def _find_prefixed_float(attrs: dict[str, str], prefixes: tuple[str, ...], default: float) -> float:
    for key, raw in attrs.items():
        if any(key.startswith(p) for p in prefixes):
            try:
                return float(raw)
            except ValueError:
                return default
    return default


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
        env = parse_raw_state(value)
        root = ET.fromstring(env.preset_data)
        changed = False
        amp_a = root.find("AmpA")
        if amp_a is not None and amp_a.attrib.get("Model", EMPTY_SLOT_GUID) != EMPTY_SLOT_GUID:
            amp_in = amp_a.find("Amp")
            if amp_in is not None and not amp_in.attrib:
                amp_in.attrib.update({"PreAmp": "5.0", "Bass": "5.0", "Middle": "5.0", "Treble": "5.0", "Presence": "5.0", "Master": "5.0"})
                changed = True
        stomp_a1 = root.find("StompA1")
        if stomp_a1 is not None and stomp_a1.attrib.get("Stomp0", EMPTY_SLOT_GUID) != EMPTY_SLOT_GUID:
            s0 = stomp_a1.find("Slot0")
            if s0 is not None and set(s0.attrib.keys()) <= {"Bypass"}:
                s0.attrib.update({"Bypass": "0", "Drive": "3.0", "Level": "5.0", "Tone": "5.0"})
                changed = True
        if changed:
            xml_out = '<?xml version="1.0" encoding="UTF-8"?>\n\n' + ET.tostring(root, encoding="unicode")
            self._raw_state = inject_preset_into_raw_state(
                bytes(value),
                xml_out,
                preset_name=root.attrib.get("PresetName", "MockPreset"),
                preset_path=root.attrib.get("PresetPath", ""),
                bypass=bool(env.bypass),
            )
        else:
            self._raw_state = bytes(value)

    def reset(self) -> None:
        self._sample_cursor = 0

    def __call__(self, audio: np.ndarray, sample_rate: int, reset: bool = False) -> np.ndarray:
        if reset:
            self.reset()
        arr = np.asarray(audio, dtype=np.float32)
        out_shape_1d = arr.ndim == 1
        mono: np.ndarray = (
            arr.astype(np.float64)
            if out_shape_1d
            else np.asarray(np.mean(arr, axis=0, dtype=np.float64), dtype=np.float64)
        )

        env = parse_raw_state(self._raw_state)
        root = ET.fromstring(env.preset_data)
        if env.bypass:
            delayed = np.pad(mono, (self.reported_latency_samples, 0))[: len(mono)]
            return delayed.astype(np.float32) if out_shape_1d else np.stack([delayed, delayed], axis=0).astype(np.float32)

        in_el = root.find("Input")
        in_gain = float(in_el.attrib.get("Input", "1")) if in_el is not None else 1.0
        idx = np.arange(len(mono), dtype=np.float64) + self._sample_cursor
        pickup_hum = 0.0022 * np.sin(2.0 * math.pi * 120.0 * idx / sample_rate)
        x = mono * in_gain + pickup_hum

        for cname in ("StompA1", "StompA2"):
            cont = root.find(cname)
            if cont is None or cont.attrib.get("Bypass", "0") == "1":
                continue
            for slot in cont:
                if slot.attrib.get("Bypass", "0") == "1":
                    continue
                if "Threshold" in slot.attrib:
                    th = float(slot.attrib["Threshold"])
                    lin_th = 10.0 ** (th / 20.0) if th < 0.0 else th * 0.01
                    win = max(1, int(0.012 * sample_rate))
                    env_sig = np.convolve(np.abs(x), np.ones(win) / win, mode="same")
                    x = np.where(env_sig >= lin_th, x, x * 0.005)
                if "Drive" in slot.attrib:
                    drive = 1.0 + 0.35 * float(slot.attrib["Drive"])
                    x = np.tanh(x * drive) * 0.85

        amp_a = root.find("AmpA")
        if amp_a is not None and amp_a.attrib.get("Bypass", "0") != "1":
            amp_in = amp_a.find("Amp")
            attrs = amp_in.attrib if amp_in is not None else {}
            gain_val = _find_prefixed_float(attrs, ("PreAmp", "Gain", "Drive"), 4.0)
            bass_val = _find_prefixed_float(attrs, ("Bass",), 5.0)
            mid_val = _find_prefixed_float(attrs, ("Middle", "Mid"), 5.0)
            treb_val = _find_prefixed_float(attrs, ("Treble",), 5.0)
            pres_val = _find_prefixed_float(attrs, ("Presence",), 5.0)
            amp_vol = float(amp_a.attrib.get("OutputVolume", "1"))

            drive = 1.0 + 0.6 * gain_val
            x = np.tanh(x * drive + 0.14 * (x * drive) ** 2) * 0.65 * amp_vol
            x = _apply_biquad(x, sample_rate, 160.0, 0.7, (bass_val - 5.0) * 1.4, "lowshelf")
            x = _apply_biquad(x, sample_rate, 900.0, 1.0, (mid_val - 5.0) * 1.4, "peaking")
            x = _apply_biquad(x, sample_rate, 3200.0, 0.7, (treb_val - 5.0) * 1.4, "highshelf")
            x = _apply_biquad(x, sample_rate, 5200.0, 0.7, (pres_val - 5.0) * 1.0, "highshelf")

        cab_a = root.find("CabA")
        cab_bypassed = cab_a is not None and cab_a.attrib.get("Bypass", "0") == "1"
        if not cab_bypassed:
            cab_in = cab_a.find("Cab") if cab_a is not None else None
            c_attrs = cab_in.attrib if cab_in is not None else {}
            x_ax = float(c_attrs.get("Mic0XAxis", "0"))
            y_ax = float(c_attrs.get("Mic0YAxis", "0"))
            dist = float(c_attrs.get("Mic0Distance", "0"))
            ang = 1.0 if float(c_attrs.get("Mic0Angle", "0")) >= 0.5 else 0.0
            nyq = 0.5 * sample_rate
            lo = max((20.0 + 35.0 * dist) / nyq, 0.001)
            hi_hz = max(1800.0, 4800.0 - 1100.0 * abs(x_ax) - 550.0 * abs(y_ax) - 450.0 * dist - 450.0 * ang)
            sos = signal.butter(4, [lo, min(hi_hz / nyq, 0.95)], btype="bandpass", output="sos")
            x = signal.sosfilt(sos, x) * 0.5

        studio = root.find("Studio")
        if not cab_bypassed and cab_a is not None and studio is not None and studio.attrib.get("Cab1_Mic2_Mute", "1") == "0":
            cab_in = cab_a.find("Cab")
            d1 = float(cab_in.attrib.get("Mic1Distance", "0")) if cab_in is not None else 0.0
            delay_samp = max(1, int(round(d1 * 24.0)))
            sign = -1.0 if studio.attrib.get("Cab1_Mic2_Phase", "0") == "1" else 1.0
            shifted = np.pad(x, (delay_samp, 0))[: len(x)]
            x = 0.5 * (x + sign * shifted)

        x_l, x_r = x.copy(), x.copy()
        for cname in ("LoopFxA", "RackA", "RackMaster"):
            cont = root.find(cname)
            if cont is None or cont.attrib.get("Bypass", "0") == "1":
                continue
            for slot in cont:
                if slot.attrib.get("Bypass", "0") == "1":
                    continue
                if "HPF" in slot.attrib:
                    hpf_hz = max(25.0, min(200.0, float(slot.attrib["HPF"])))
                    sos_h = signal.butter(2, hpf_hz / (0.5 * sample_rate), btype="highpass", output="sos")
                    x_l, x_r = signal.sosfilt(sos_h, x_l), signal.sosfilt(sos_h, x_r)
                if "LPF" in slot.attrib:
                    lpf_hz = max(2500.0, min(0.45 * sample_rate, float(slot.attrib["LPF"])))
                    sos_l = signal.butter(2, lpf_hz / (0.5 * sample_rate), btype="lowpass", output="sos")
                    x_l, x_r = signal.sosfilt(sos_l, x_l), signal.sosfilt(sos_l, x_r)
                for pkey, freq, kind in (("LowGain", 120.0, "lowshelf"), ("MidGain", 950.0, "peaking"), ("HighGain", 4200.0, "highshelf")):
                    if pkey in slot.attrib:
                        gdb = float(slot.attrib[pkey])
                        x_l = _apply_biquad(x_l, sample_rate, freq, 2.5 if kind == "peaking" else 0.7, gdb, kind)
                        x_r = _apply_biquad(x_r, sample_rate, freq, 2.5 if kind == "peaking" else 0.7, gdb, kind)
                if any(k in slot.attrib for k in ("Mix", "DecayTime", "DelayTime", "Depth")):
                    mix = max(0.0, min(0.5, float(slot.attrib.get("Mix", "25")) / 100.0 * 0.5))
                    d_l = int(0.037 * sample_rate)
                    d_r = int(0.053 * sample_rate)
                    tap_l = np.pad(x_l, (d_l, 0))[: len(x_l)] * 0.55 + np.pad(x_l, (d_l * 3, 0))[: len(x_l)] * 0.25
                    tap_r = np.pad(x_r, (d_r, 0))[: len(x_r)] * 0.55 + np.pad(x_r, (d_r * 3, 0))[: len(x_r)] * 0.25
                    x_l = x_l + mix * tap_l
                    x_r = x_r + mix * tap_r

        studio_vol = float(studio.attrib.get("OutputVolume", "1")) if studio is not None else 1.0
        out_el = root.find("Output")
        out_gain = (float(out_el.attrib.get("Output", "1")) if out_el is not None else 1.0) * studio_vol
        x_l, x_r = x_l * out_gain, x_r * out_gain

        meta = root.find("MetaInfo")
        if meta is not None and "demo_hiss" in meta.attrib.get("KeyWords", "").lower():
            burst_mask = ((idx // int(4.0 * sample_rate)) % 2 == 0) & ((idx % int(4.0 * sample_rate)) < int(0.5 * sample_rate))
            noise = self._rng.standard_normal(len(x_l)) * (10.0 ** (-18.0 / 20.0))
            hiss = np.where(burst_mask, noise, 0.0)
            x_l, x_r = x_l + hiss, x_r + hiss

        self._sample_cursor += len(mono)
        dl = np.pad(x_l, (self.reported_latency_samples, 0))[: len(mono)]
        dr = np.pad(x_r, (self.reported_latency_samples, 0))[: len(mono)]
        out_2d = np.stack([dl, dr], axis=0).astype(np.float32)
        return out_2d[0] if out_shape_1d else out_2d
