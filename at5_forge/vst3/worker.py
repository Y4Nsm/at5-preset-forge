"""Isolated VST3 / mock worker subprocess communicating via NDJSON over stdio."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Protocol, cast

import numpy as np
import soundfile as sf
from scipy import signal

from at5_forge.codec.raw_state import inject_preset_into_raw_state, parse_raw_state
from at5_forge.constants import (
    CANARY_FLATNESS_THRESHOLD,
    CANARY_PEAK_THRESHOLD_DBFS,
    CANARY_PRE_FLUSH_S,
    CANARY_SILENCE_S,
    CONTAINER_SLOT_COUNTS,
    RENDER_FLUSH_SILENCE_S,
    SETTLE_CONVERGENCE_TOL,
    SETTLE_MAX_WAIT_S,
    SETTLE_MIN_WIN32_PUMP_S,
)

_WIN32 = sys.platform == "win32"
_GUID_ATTR_RE = re.compile(r'\bGUID="[^"]*"')


def _normalize_xml_for_cache(preset_xml: str) -> str:
    """Strip volatile per-compile root GUID so identical presets hit the worker SHA-256 cache."""
    return _GUID_ATTR_RE.sub('GUID=""', preset_xml, count=1)


def _suppress_win32_error_dialogs() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002)
    except Exception:
        pass


class PluginEngine(Protocol):
    """Minimal protocol satisfied by both pedalboard VST3 plugins and MockPluginEngine."""

    reported_latency_samples: int

    @property
    def raw_state(self) -> bytes: ...

    @raw_state.setter
    def raw_state(self, value: bytes) -> None: ...

    def __call__(self, audio: np.ndarray, sample_rate: int, reset: bool = False) -> np.ndarray: ...


def _pump_win32_once() -> None:
    if sys.platform != "win32":
        return
    if not _WIN32:
        return
    from ctypes import wintypes

    user32: Any = ctypes.WinDLL("user32", use_last_error=True)
    msg = wintypes.MSG()
    while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))


def _settle_engine(engine: PluginEngine, sr: int = 44100, *, is_mock: bool) -> float:
    """Run Phase 0 Win32 message pump (>=1.5 s) + 2-probe convergence on real VST3."""
    if is_mock:
        return 0.0
    t0 = time.perf_counter()
    zeros = np.zeros((2, int(0.05 * sr)), dtype=np.float32)
    t_arr = np.arange(int(0.08 * sr), dtype=np.float32) / sr
    probe_s = (0.25 * np.sin(2.0 * np.pi * 220.0 * t_arr)).astype(np.float32)
    probe = np.stack([probe_s, probe_s], axis=0)

    while time.perf_counter() - t0 < SETTLE_MIN_WIN32_PUMP_S:
        _pump_win32_once()
        _ = engine(zeros, sr, reset=False)
        time.sleep(0.02)

    prev: np.ndarray | None = None
    stable = 0
    while time.perf_counter() - t0 < SETTLE_MAX_WAIT_S:
        _pump_win32_once()
        _ = engine(zeros, sr, reset=False)
        out = engine(probe, sr, reset=False)
        rms = float(np.sqrt(np.mean(out ** 2)))
        if prev is not None and rms > 1e-4 and float(np.max(np.abs(out - prev))) < SETTLE_CONVERGENCE_TOL:
            stable += 1
            if stable >= 2:
                break
        else:
            stable = 0
        prev = out
        time.sleep(0.02)
    return time.perf_counter() - t0


def _wiener_flatness_200_8k(samples: np.ndarray, sr: int) -> float:
    if len(samples) < 32:
        return 0.0
    nperseg = min(512, len(samples))
    freqs, spec = signal.welch(samples.astype(np.float64), fs=sr, nperseg=nperseg)
    band = spec[(freqs >= 200.0) & (freqs <= 8000.0)]
    pos = band[band > 0.0]
    if len(pos) < 10:
        return 0.0
    return float(np.exp(np.mean(np.log(pos))) / np.mean(pos))


def _atomic_write_wav(path: Path, data_ch_n: np.ndarray, sr: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.stem}.", suffix=".wav", dir=str(path.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        sf.write(str(tmp_path), data_ch_n.T, sr, subtype="FLOAT")
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


class WorkerSession:
    """Stateful command processor operating inside the isolated worker subprocess."""

    def __init__(self, engine: PluginEngine, backend: str) -> None:
        self.engine = engine
        self.backend = backend
        self.is_mock = backend == "mock"
        self.template_raw_state = bytes(engine.raw_state)
        self.last_state_hash: str | None = None
        self.reload_count: int = 0

    def _apply_preset_if_changed(self, preset_xml: str, preset_name: str, bypass: bool) -> bool:
        norm_xml = _normalize_xml_for_cache(preset_xml)
        key_bytes = json.dumps([norm_xml, preset_name, bypass], sort_keys=True).encode("utf-8")
        digest = hashlib.sha256(key_bytes).hexdigest()
        if digest == self.last_state_hash:
            return True
        blob = inject_preset_into_raw_state(
            self.template_raw_state,
            preset_xml,
            preset_name=preset_name,
            preset_path="",
            bypass=bypass,
        )
        self.engine.raw_state = blob
        _settle_engine(self.engine, is_mock=self.is_mock)
        self.last_state_hash = digest
        self.reload_count += 1
        return False

    def handle_command(self, req: dict[str, Any]) -> dict[str, Any]:
        cmd = str(req.get("cmd", ""))
        if cmd == "ping":
            return {
                "ok": True,
                "backend": self.backend,
                "reload_count": self.reload_count,
                "reported_latency_samples": int(getattr(self.engine, "reported_latency_samples", 0)),
            }

        if cmd == "render":
            preset_xml = str(req["preset_xml"])
            preset_name = str(req.get("preset_name", "ForgePreset"))
            bypass = bool(req.get("bypass", False))
            in_path = Path(str(req["input_wav"]))
            out_path = Path(str(req["output_wav"]))

            cache_hit = self._apply_preset_if_changed(preset_xml, preset_name, bypass)
            audio_nf, sr = sf.read(str(in_path), dtype="float32", always_2d=True)
            mono = np.mean(audio_nf, axis=1, dtype=np.float32) if audio_nf.shape[1] != 2 else None
            buf_2ch = np.stack([mono, mono], axis=0) if mono is not None else np.ascontiguousarray(audio_nf.T, dtype=np.float32)

            flush_zeros = np.zeros((2, int(RENDER_FLUSH_SILENCE_S * sr)), dtype=np.float32)
            _ = self.engine(flush_zeros, sr, reset=True)
            rendered = np.asarray(self.engine(buf_2ch, sr, reset=False), dtype=np.float32)
            if rendered.ndim == 1:
                rendered = np.stack([rendered, rendered], axis=0)
            _atomic_write_wav(out_path, rendered, sr)
            return {
                "ok": True,
                "cache_hit": cache_hit,
                "reload_count": self.reload_count,
                "reported_latency_samples": int(getattr(self.engine, "reported_latency_samples", 0)),
                "sample_rate": sr,
                "frames": int(rendered.shape[1]),
            }

        if cmd == "canary":
            preset_xml = str(req["preset_xml"])
            preset_name = str(req.get("preset_name", "Canary"))
            sr = int(req.get("sample_rate", 44100))
            cache_hit = self._apply_preset_if_changed(preset_xml, preset_name, False)

            pre_zeros = np.zeros((2, int(CANARY_PRE_FLUSH_S * sr)), dtype=np.float32)
            _ = self.engine(pre_zeros, sr, reset=True)

            chunk_n = int(0.5 * sr)
            num_chunks = max(1, int(round(CANARY_SILENCE_S / 0.5)))
            zeros_chunk = np.zeros((2, chunk_n), dtype=np.float32)
            max_pk_db = -240.0
            max_flat = 0.0
            burst_windows = 0
            for _ in range(num_chunks):
                y = np.asarray(self.engine(zeros_chunk, sr, reset=False), dtype=np.float32)
                if y.ndim == 2:
                    ch_peaks = np.max(np.abs(y), axis=1)
                    pk_lin = float(np.max(ch_peaks))
                    loud_ch = y[int(np.argmax(ch_peaks))]
                else:
                    pk_lin = float(np.max(np.abs(y)))
                    loud_ch = y
                pk_db = float(20.0 * np.log10(max(pk_lin, 1e-12)))
                flat = _wiener_flatness_200_8k(loud_ch, sr) if pk_db > -60.0 else 0.0
                max_pk_db = max(max_pk_db, pk_db)
                max_flat = max(max_flat, flat)
                if pk_db > CANARY_PEAK_THRESHOLD_DBFS and flat > CANARY_FLATNESS_THRESHOLD:
                    burst_windows += 1

            return {
                "ok": True,
                "cache_hit": cache_hit,
                "authorized": burst_windows == 0,
                "max_peak_db": round(max_pk_db, 2),
                "max_flatness": round(max_flat, 4),
                "burst_windows": burst_windows,
            }

        if cmd == "reflect":
            preset_xml = str(req["preset_xml"])
            preset_name = str(req.get("preset_name", "Reflect"))
            cache_hit = self._apply_preset_if_changed(preset_xml, preset_name, False)
            env = parse_raw_state(bytes(self.engine.raw_state))
            rb = ET.fromstring(env.preset_data)
            reflected: dict[str, Any] = {}
            amp_in = rb.find("./AmpA/Amp")
            if amp_in is not None and amp_in.attrib:
                reflected["AmpA"] = dict(amp_in.attrib)
            cab_in = rb.find("./CabA/Cab")
            if cab_in is not None and cab_in.attrib:
                reflected["CabA"] = dict(cab_in.attrib)
            for tag, cap in CONTAINER_SLOT_COUNTS.items():
                cont = rb.find(tag)
                if cont is None:
                    continue
                slots_out = {}
                for i in range(cap):
                    slot_el = cont.find(f"Slot{i}")
                    if slot_el is not None and slot_el.attrib:
                        slots_out[f"Slot{i}"] = dict(slot_el.attrib)
                if slots_out:
                    reflected[tag] = slots_out
            return {"ok": True, "cache_hit": cache_hit, "reflected": reflected}

        return {"ok": False, "error": f"Unknown worker command: {cmd!r}"}


def _load_engine(vst3_path: str | None, use_mock: bool) -> tuple[PluginEngine, str]:
    if use_mock:
        from at5_forge.vst3.mock_engine import MockPluginEngine

        return MockPluginEngine(), "mock"
    if not vst3_path:
        raise ValueError("Either --vst3 PATH or --mock must be provided")
    import pedalboard

    plugin = cast(PluginEngine, pedalboard.load_plugin(vst3_path))
    _settle_engine(plugin, is_mock=False)
    return plugin, "vst3"


def main(argv: list[str] | None = None) -> int:
    _suppress_win32_error_dialogs()
    parser = argparse.ArgumentParser(description="Isolated AmpliTube 5 VST3 / mock worker")
    parser.add_argument("--vst3", help="Path to AmpliTube 5.vst3")
    parser.add_argument("--mock", action="store_true", help="Use deterministic MockPluginEngine")
    args = parser.parse_args(argv)

    engine, backend = _load_engine(args.vst3, bool(args.mock))
    session = WorkerSession(engine, backend)
    print(json.dumps({"status": "ready", "backend": backend}), flush=True)

    for line in sys.stdin:
        text = line.strip()
        if not text:
            continue
        try:
            req = json.loads(text)
        except json.JSONDecodeError as exc:
            print(json.dumps({"ok": False, "error": f"Invalid JSON: {exc}"}), flush=True)
            continue

        if req.get("cmd") == "shutdown":
            print(json.dumps({"ok": True, "shutdown": True}), flush=True)
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(0)

        try:
            resp = session.handle_command(req)
        except Exception as exc:
            resp = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        print(json.dumps(resp), flush=True)

    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == "__main__":
    raise SystemExit(main())
