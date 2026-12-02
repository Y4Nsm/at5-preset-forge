"""Wet-FX DSP feature extractors: band stereo coherence, STFT LFO rate/depth, and reverb tail RT60/color."""

from __future__ import annotations

from typing import Any

import numpy as np
from scipy import signal

from at5_forge.dsp.metrics import apply_hpf_10hz
from at5_forge.dsp.nonlinear import compute_schroeder_t15_ms

_COHERENCE_BANDS: tuple[tuple[str, float, float], ...] = (
    ("low_80_300", 80.0, 300.0),
    ("mid_300_1500", 300.0, 1500.0),
    ("high_1500_5000", 1500.0, 5000.0),
    ("air_5000_10000", 5000.0, 10000.0),
)


def compute_band_coherence(audio: np.ndarray, sr: int) -> dict[str, float]:
    """Compute signed L/R normalized cross-spectral coherence across 4 frequency bands."""
    x = apply_hpf_10hz(audio, sr)
    if x.ndim < 2 or x.shape[0] < 2 or x.shape[-1] < 64:
        return {name: 1.0 for name, _, _ in _COHERENCE_BANDS}

    nperseg = min(2048, x.shape[-1])
    freqs, p_xx = signal.welch(x[0], fs=sr, nperseg=nperseg)
    _, p_yy = signal.welch(x[1], fs=sr, nperseg=nperseg)
    _, p_xy = signal.csd(x[0], x[1], fs=sr, nperseg=nperseg)
    denom = np.sqrt(np.maximum(p_xx * p_yy, 1e-24))
    coh = np.real(p_xy) / denom

    out: dict[str, float] = {}
    for name, lo, hi in _COHERENCE_BANDS:
        hi_eff = min(hi, 0.48 * sr)
        mask = (freqs >= lo) & (freqs <= hi_eff)
        if not np.any(mask):
            out[name] = 1.0
            continue
        weights = np.maximum(0.5 * (p_xx[mask] + p_yy[mask]), 1e-24)
        val = float(np.sum(coh[mask] * weights) / np.sum(weights))
        out[name] = round(max(-1.0, min(1.0, val)), 4)
    return out


def estimate_lfo_modulation(audio: np.ndarray, sr: int) -> dict[str, float | bool]:
    """Estimate modulation LFO rate (0.15..4.0 Hz) and depth (dB) from 500-4000 Hz STFT envelope."""
    x = apply_hpf_10hz(audio, sr)
    n = x.shape[-1]
    if n / sr < 2.0:
        return {"lfo_detected": False, "lfo_rate_hz": 0.0, "lfo_depth_db": 0.0}

    nperseg = min(512, n)
    noverlap = nperseg // 2
    hop = max(1, nperseg - noverlap)
    env_rate = sr / hop
    if x.ndim == 2 and x.shape[0] >= 2:
        freqs, _, z_l = signal.stft(x[0], fs=sr, nperseg=nperseg, noverlap=noverlap)
        _, _, z_r = signal.stft(x[1], fs=sr, nperseg=nperseg, noverlap=noverlap)
        pwr = 0.5 * (np.abs(z_l) ** 2 + np.abs(z_r) ** 2)
    else:
        mono = x[0] if x.ndim == 2 else x
        freqs, _, z = signal.stft(mono, fs=sr, nperseg=nperseg, noverlap=noverlap)
        pwr = np.abs(z) ** 2

    band_mask = (freqs >= 500.0) & (freqs <= min(4000.0, 0.45 * sr))
    if not np.any(band_mask) or pwr.shape[1] < 16:
        return {"lfo_detected": False, "lfo_rate_hz": 0.0, "lfo_depth_db": 0.0}

    band_env = np.sum(pwr[band_mask], axis=0)
    if float(np.max(band_env)) <= 1e-12:
        return {"lfo_detected": False, "lfo_rate_hz": 0.0, "lfo_depth_db": 0.0}

    db_env = 10.0 * np.log10(np.maximum(band_env, 1e-18))
    db_detrend = signal.detrend(db_env, type="linear")
    lfo_depth_db = float(2.0 * np.sqrt(2.0) * np.std(db_detrend))

    win = np.hanning(len(db_detrend))
    mod_spec = np.abs(np.fft.rfft(db_detrend * win)) ** 2
    mod_freqs = np.fft.rfftfreq(len(db_detrend), 1.0 / env_rate)
    lfo_mask = (mod_freqs >= 0.15) & (mod_freqs <= 4.0)
    if not np.any(lfo_mask):
        return {"lfo_detected": False, "lfo_rate_hz": 0.0, "lfo_depth_db": round(lfo_depth_db, 3)}

    sub_spec = mod_spec[lfo_mask]
    sub_freqs = mod_freqs[lfo_mask]
    pk_i = int(np.argmax(sub_spec))
    pk_hz = float(sub_freqs[pk_i])
    med = max(float(np.median(sub_spec)), 1e-24)
    prom_db = float(10.0 * np.log10(max(float(sub_spec[pk_i]), 1e-24) / med))
    detected = (lfo_depth_db >= 1.2) and (prom_db >= 4.0)
    return {
        "lfo_detected": bool(detected),
        "lfo_rate_hz": round(pk_hz if detected else 0.0, 3),
        "lfo_depth_db": round(lfo_depth_db, 3),
    }


def estimate_reverb_tail(audio: np.ndarray, sr: int) -> dict[str, float]:
    """Estimate reverb RT60 (s) and late-tail spectral tilt (2-8 kHz vs 150-800 Hz, dB)."""
    x = apply_hpf_10hz(audio, sr)
    n = x.shape[-1]
    if n < int(0.45 * sr):
        return {"rt60_s": 0.0, "tail_color_tilt_db": 0.0}

    pow_env = np.mean(x ** 2, axis=0) if x.ndim == 2 else (x ** 2)
    win = max(1, int(0.015 * sr))
    sm = np.convolve(pow_env, np.ones(win) / win, mode="same")
    pk = int(np.argmax(sm))
    tail_raw = x[..., pk:]
    if tail_raw.shape[-1] < int(0.35 * sr):
        return {"rt60_s": 0.0, "tail_color_tilt_db": 0.0}

    tail_mono = np.sqrt(np.mean(tail_raw ** 2, axis=0)) if tail_raw.ndim == 2 else tail_raw
    t15_ms, _ = compute_schroeder_t15_ms(tail_mono, sr, noise_floor_dbfs=-75.0)
    # Also compute -5..-25 dB Schroeder slope when decay span permits
    energy = tail_mono ** 2
    edc = np.cumsum(energy[::-1])[::-1]
    edc_db = 10.0 * np.log10(np.maximum(edc / max(float(edc[0]), 1e-24), 1e-12))
    hi_i = np.where(edc_db <= -5.0)[0]
    lo_i = np.where(edc_db <= -25.0)[0]
    if len(hi_i) > 0 and len(lo_i) > 0 and int(lo_i[0]) - int(hi_i[0]) >= 16:
        i0, i1 = int(hi_i[0]), int(lo_i[0])
        t_s = np.arange(i0, i1 + 1, dtype=np.float64) / sr
        slope, _ = np.polyfit(t_s, edc_db[i0 : i1 + 1], 1)
        rt60 = (-60.0 / slope) if slope < -0.5 else (4.0 * t15_ms / 1000.0)
    else:
        rt60 = 4.0 * t15_ms / 1000.0
    rt60 = max(0.05, min(8.0, float(rt60)))

    s0 = min(tail_raw.shape[-1], int(0.10 * sr))
    s1 = min(tail_raw.shape[-1], int(0.60 * sr))
    late = tail_raw[..., s0:s1]
    if late.shape[-1] < 64:
        tilt_db = 0.0
    else:
        w = np.hanning(late.shape[-1])
        if late.ndim == 2:
            spec = np.mean(np.abs(np.fft.rfft(late * w, axis=-1)) ** 2, axis=0)
        else:
            spec = np.abs(np.fft.rfft(late * w)) ** 2
        freqs = np.fft.rfftfreq(late.shape[-1], 1.0 / sr)
        e_lo = float(np.sum(spec[(freqs >= 150.0) & (freqs <= 800.0)]))
        e_hi = float(np.sum(spec[(freqs >= 2000.0) & (freqs <= min(8000.0, 0.45 * sr))]))
        tilt_db = float(10.0 * np.log10(max(e_hi, 1e-24) / max(e_lo, 1e-24)))

    return {"rt60_s": round(rt60, 3), "tail_color_tilt_db": round(tilt_db, 2)}


def extract_wet_features(audio: np.ndarray, sr: int) -> dict[str, Any]:
    """Return band coherence, LFO modulation rate/depth, and reverb tail RT60/color."""
    return {
        "band_coherence": compute_band_coherence(audio, sr),
        "lfo": estimate_lfo_modulation(audio, sr),
        "reverb_tail": estimate_reverb_tail(audio, sr),
    }
