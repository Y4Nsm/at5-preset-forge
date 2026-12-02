"""Reference guitar stem profiler (double-track L/R aware, loudness-invariant 1/2-oct LSD)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import numpy as np
import soundfile as sf
from pydantic import BaseModel, ConfigDict, Field
from scipy import signal

from at5_forge.dsp.metrics import apply_hpf_10hz, compute_mono_correlation
from at5_forge.dsp.wet_features import extract_wet_features


class ReferenceProfile(BaseModel):
    """Advisory spectral profile extracted from an isolated reference guitar stem."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    advisory_only: bool = True
    sample_rate: int
    rho_lr: float
    double_tracked_detected: bool
    bands_db: dict[str, float]
    envelope_freqs_hz: list[float] = Field(default_factory=list)
    envelope_half_oct_db: list[float] = Field(default_factory=list)
    alerts: list[str] = Field(default_factory=list)
    wet_features: dict[str, Any] = Field(default_factory=dict)


def _compute_welch_psd(audio: np.ndarray, sr: int) -> tuple[np.ndarray, np.ndarray]:
    x = apply_hpf_10hz(audio, sr)
    if x.ndim == 2 and x.shape[0] >= 2:
        nperseg = min(4096, x.shape[1])
        freqs, p_l = signal.welch(x[0], fs=sr, nperseg=nperseg)
        _, p_r = signal.welch(x[1], fs=sr, nperseg=nperseg)
        return np.asarray(freqs, dtype=np.float64), np.asarray(0.5 * (p_l + p_r), dtype=np.float64)
    mono = x[0] if x.ndim == 2 else x
    nperseg = min(4096, len(mono))
    freqs, psd = signal.welch(mono, fs=sr, nperseg=nperseg)
    return np.asarray(freqs, dtype=np.float64), np.asarray(psd, dtype=np.float64)


def _bands_from_psd(freqs: np.ndarray, psd: np.ndarray, sr: int, tuning_root_hz: float) -> dict[str, float]:
    sub_hi = 45.0 if tuning_root_hz < 65.0 else 70.0
    nyq = 0.5 * sr
    bands = [
        ("sub_rumble", 20.0, sub_hi),
        ("thump_fundamental", sub_hi, 160.0),
        ("low_mid_mud", 160.0, 350.0),
        ("body_honk", 350.0, 800.0),
        ("mid_bark", 800.0, 2000.0),
        ("presence_bite", 2000.0, 5200.0),
        ("fizz_zone", 5200.0, 11000.0),
        ("ultrasonic_air", 11000.0, min(20000.0, nyq)),
    ]
    total_e = max(float(np.sum(psd[(freqs >= 20.0) & (freqs <= min(20000.0, nyq))])), 1e-24)
    out: dict[str, float] = {}
    for name, lo, hi in bands:
        mask = (freqs >= lo) & (freqs < hi) if name != "ultrasonic_air" else (freqs >= lo) & (freqs <= hi)
        band_e = float(np.sum(psd[mask]))
        out[name] = round(float(10.0 * np.log10(max(band_e, 1e-24) / total_e)), 3)
    return out


def compute_half_octave_envelope(
    power_spec: np.ndarray,
    freqs: np.ndarray,
    sr: int,
    *,
    num_points: int = 24,
) -> tuple[list[float], list[float]]:
    """Compute mean-subtracted 1/2-octave smoothed log envelope spanning 200 Hz..11.3 kHz."""
    f_hi = min(11300.0, 0.45 * sr)
    centers = np.geomspace(200.0, max(400.0, f_hi), num=num_points)
    half_factor = 2.0 ** 0.25
    vals: list[float] = []
    for fc in centers:
        lo = fc / half_factor
        hi = fc * half_factor
        mask = (freqs >= lo) & (freqs <= hi)
        if np.any(mask):
            p = float(np.mean(power_spec[mask]))
        else:
            idx = int(np.argmin(np.abs(freqs - fc)))
            p = float(power_spec[idx])
        vals.append(float(10.0 * np.log10(max(p, 1e-24))))
    arr = np.asarray(vals, dtype=np.float64)
    centered = arr - float(np.mean(arr))
    return [round(float(f), 2) for f in centers], [round(float(v), 4) for v in centered]


def profile_reference_audio(
    audio: np.ndarray,
    sr: int,
    *,
    tuning_root_hz: float = 82.41,
) -> ReferenceProfile:
    """Analyze isolated reference stem audio (double-tracked L/R averaging when rho_LR < 0.35)."""
    x = np.asarray(audio, dtype=np.float64)
    if x.ndim == 2 and x.shape[0] >= 2:
        rho_lr = compute_mono_correlation(x[:2])
        double_tracked = rho_lr < 0.35
    else:
        rho_lr = 1.0
        double_tracked = False

    freqs, psd = _compute_welch_psd(x, sr)
    bands_db = _bands_from_psd(freqs, psd, sr, tuning_root_hz)
    env_freqs, env_db = compute_half_octave_envelope(psd, freqs, sr)

    alerts: list[str] = []
    if double_tracked:
        alerts.append(f"Double-tracked stereo stem detected (rho_LR={rho_lr:.3f} < 0.35); averaged L/R power spectra.")
    e_hi = float(np.sum(psd[(freqs >= 6000.0) & (freqs <= min(20000.0, 0.5 * sr))]))
    e_core = max(float(np.sum(psd[(freqs >= 200.0) & (freqs <= 5000.0)])), 1e-24)
    hi_ratio_db = 10.0 * np.log10(max(e_hi, 1e-24) / e_core)
    if hi_ratio_db > -10.0 or bands_db.get("ultrasonic_air", -90.0) > -26.0:
        alerts.append(
            f"Possible cymbal or AI-stem separation bleed (>6 kHz ratio={hi_ratio_db:.1f} dB, ultrasonic={bands_db.get('ultrasonic_air')} dB)."
        )
    if bands_db.get("sub_rumble", -90.0) > -14.0:
        alerts.append(
            f"Possible kick/bass bleed in sub_rumble ({bands_db['sub_rumble']:.1f} dB > -14.0 dB)."
        )

    return ReferenceProfile(
        advisory_only=True,
        sample_rate=int(sr),
        rho_lr=round(float(rho_lr), 4),
        double_tracked_detected=double_tracked,
        bands_db=bands_db,
        envelope_freqs_hz=env_freqs,
        envelope_half_oct_db=env_db,
        alerts=alerts,
        wet_features=extract_wet_features(x, sr),
    )


def profile_reference_file(path: Path, *, tuning_root_hz: float = 82.41) -> ReferenceProfile:
    """Load an audio file from disk and build an advisory ReferenceProfile."""
    data_nf, sr = sf.read(str(path), dtype="float32", always_2d=True)
    arr = np.ascontiguousarray(data_nf.T, dtype=np.float64)
    if arr.shape[0] == 1:
        arr = arr[0]
    return profile_reference_audio(arr, int(sr), tuning_root_hz=tuning_root_hz)


def compute_masked_ref_lsd(
    rendered_audio: np.ndarray,
    sr: int,
    ref: ReferenceProfile,
    *,
    f_min: float = 150.0,
    f_max: float = 6000.0,
) -> float:
    """Compute bleed-masked 1/2-octave LSD (dB) strictly inside [f_min, f_max] vs ReferenceProfile."""
    ref_freqs = np.asarray(ref.envelope_freqs_hz, dtype=np.float64)
    ref_env = np.asarray(ref.envelope_half_oct_db, dtype=np.float64)
    if len(ref_freqs) == 0:
        return 0.0
    freqs, psd = _compute_welch_psd(np.asarray(rendered_audio, dtype=np.float64), sr)
    rend_freqs_l, rend_env_l = compute_half_octave_envelope(psd, freqs, sr, num_points=len(ref_freqs))
    rend_freqs = np.asarray(rend_freqs_l, dtype=np.float64)
    rend_env = np.asarray(rend_env_l, dtype=np.float64)
    if len(ref_freqs) != len(rend_freqs) or not np.allclose(ref_freqs, rend_freqs, rtol=1e-3):
        rend_env = np.interp(ref_freqs, rend_freqs, rend_env)
    mask = (ref_freqs >= f_min) & (ref_freqs <= f_max)
    if not np.any(mask):
        mask = np.ones_like(ref_freqs, dtype=bool)
    r_sub = ref_env[mask] - float(np.mean(ref_env[mask]))
    y_sub = rend_env[mask] - float(np.mean(rend_env[mask]))
    return round(float(np.sqrt(np.mean((y_sub - r_sub) ** 2))), 3)


def compare_to_reference(
    rendered_audio: np.ndarray,
    sr: int,
    ref: ReferenceProfile,
    *,
    tuning_root_hz: float = 82.41,
) -> dict[str, Any]:
    """Compare rendered audio against ReferenceProfile (loudness-invariant LSD and 8-band deltas)."""
    rend_prof = profile_reference_audio(rendered_audio, sr, tuning_root_hz=tuning_root_hz)
    ref_freqs = np.asarray(ref.envelope_freqs_hz, dtype=np.float64)
    ref_env = np.asarray(ref.envelope_half_oct_db, dtype=np.float64)
    rend_freqs = np.asarray(rend_prof.envelope_freqs_hz, dtype=np.float64)
    rend_env = np.asarray(rend_prof.envelope_half_oct_db, dtype=np.float64)
    if len(ref_freqs) != len(rend_freqs) or not np.allclose(ref_freqs, rend_freqs, rtol=1e-3):
        rend_interp = np.interp(ref_freqs, rend_freqs, rend_env)
        rend_interp = rend_interp - float(np.mean(rend_interp))
    else:
        rend_interp = rend_env
    lsd_db = float(np.sqrt(np.mean((rend_interp - ref_env) ** 2))) if len(ref_env) else 0.0
    masked_lsd = compute_masked_ref_lsd(rendered_audio, sr, ref)
    band_deltas = {
        k: round(rend_prof.bands_db.get(k, -90.0) - ref.bands_db.get(k, -90.0), 3)
        for k in ref.bands_db
    }
    wet_cmp: dict[str, Any] = {}
    if ref.wet_features and rend_prof.wet_features:
        rc = ref.wet_features.get("band_coherence", {})
        yc = rend_prof.wet_features.get("band_coherence", {})
        rl = ref.wet_features.get("lfo", {})
        yl = rend_prof.wet_features.get("lfo", {})
        rr = ref.wet_features.get("reverb_tail", {})
        yr = rend_prof.wet_features.get("reverb_tail", {})
        wet_cmp = {
            "band_coherence_deltas": {k: round(float(yc.get(k, 1.0)) - float(rc.get(k, 1.0)), 4) for k in rc},
            "lfo_rate_delta_hz": round(float(yl.get("lfo_rate_hz", 0.0)) - float(rl.get("lfo_rate_hz", 0.0)), 3),
            "rt60_delta_s": round(float(yr.get("rt60_s", 0.0)) - float(rr.get("rt60_s", 0.0)), 3),
        }
    return {
        "advisory_only": True,
        "lsd_half_oct_db": round(lsd_db, 3),
        "masked_lsd_150_6k_db": masked_lsd,
        "band_deltas_db": band_deltas,
        "double_tracked_detected": ref.double_tracked_detected,
        "rho_lr_ref": ref.rho_lr,
        "wet_comparison": wet_cmp,
        "alerts": list(ref.alerts),
    }
