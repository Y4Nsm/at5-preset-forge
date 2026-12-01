"""DI manifest loader, user-DI validator, 99th-pct pickup anchoring, and latency alignment."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from pydantic import BaseModel, ConfigDict, Field
from scipy import signal

from at5_forge.constants import PICKUP_ANCHOR_PEAK_DBFS, REPORTED_LATENCY_SAMPLES


class DIValidationError(ValueError):
    """Raised when a user DI recording or manifest fails physical/integrity checks."""


class DISegment(BaseModel):
    """Timestamp window for a single DI musical/diagnostic segment."""

    model_config = ConfigDict(extra="forbid")

    name: str
    start_s: float = Field(ge=0.0)
    end_s: float = Field(gt=0.0)
    purpose: str = ""


class DIManifest(BaseModel):
    """Contract describing segment layout and nominal capture settings of a DI pack."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0"
    license: str = "CC0-1.0"
    release_asset_name: str = ""
    audio_file: str = ""
    sha256: str | None = None
    sample_rate: int = 48000
    channels: int = 1
    pickup_class: str = "humbucker_paf"
    tuning_root_hz: float = 82.41
    anchor_segment: str = "power_chord_sustain"
    anchor_peak_dbfs: float = -8.0
    segments: list[DISegment]

    def segment_map(self) -> dict[str, tuple[float, float]]:
        return {seg.name: (seg.start_s, seg.end_s) for seg in self.segments}


@dataclass(frozen=True, slots=True)
class LoadedDI:
    """Validated, pickup-anchored mono DI signal ready for dual-mono VST3 rendering."""

    samples: np.ndarray
    sample_rate: int
    segments: dict[str, tuple[float, float]]
    pickup_class: str
    applied_trim_db: float


def load_di_manifest(path: Path) -> DIManifest:
    """Load and validate di-manifest.json."""
    return DIManifest.model_validate_json(path.read_text(encoding="utf-8"))


def validate_user_di(samples: np.ndarray, sr: int, manifest: DIManifest) -> dict[str, float]:
    """Validate finite samples, headroom (< -0.5 dBFS), length, and silence-floor SNR."""
    x = np.asarray(samples, dtype=np.float64)
    if x.ndim != 1 or len(x) < sr:
        raise DIValidationError("DI audio must be a 1D mono array of at least 1.0 s")
    if not np.all(np.isfinite(x)):
        raise DIValidationError("DI audio contains NaN or Inf samples")

    peak = float(np.max(np.abs(x)))
    peak_dbfs = 20.0 * np.log10(max(peak, 1e-12))
    if peak_dbfs >= -0.5:
        raise DIValidationError(f"DI audio clips or lacks headroom (peak={peak_dbfs:.2f} dBFS >= -0.5 dBFS)")

    dur_s = len(x) / sr
    segs = manifest.segment_map()
    if "power_chord_sustain" in segs and dur_s < segs["power_chord_sustain"][1]:
        raise DIValidationError(f"DI duration {dur_s:.2f}s shorter than anchor segment end")

    snr_db = 90.0
    if "silence_pre" in segs:
        s0, s1 = segs["silence_pre"]
        sil = x[int(s0 * sr) : int(min(s1, dur_s) * sr)]
        if len(sil) > 0:
            noise_rms = float(np.sqrt(np.mean(sil ** 2)))
            if noise_rms > 1e-10:
                snr_db = peak_dbfs - (20.0 * np.log10(noise_rms))
                if snr_db < 45.0:
                    raise DIValidationError(f"DI silence SNR too noisy ({snr_db:.1f} dB < 45 dB)")

    return {"peak_dbfs": round(peak_dbfs, 2), "snr_db": round(snr_db, 2), "duration_s": round(dur_s, 3)}


def anchor_di_by_pickup(
    samples: np.ndarray,
    sr: int,
    manifest: DIManifest,
    pickup_class: str | None = None,
) -> tuple[np.ndarray, float]:
    """Scale DI by a single global scalar so 99th-pct active power_chord peak hits pickup target."""
    x = np.asarray(samples, dtype=np.float64)
    pclass = pickup_class or manifest.pickup_class
    target_peak_db = PICKUP_ANCHOR_PEAK_DBFS.get(pclass, -8.0)

    segs = manifest.segment_map()
    if manifest.anchor_segment in segs:
        s0, s1 = segs[manifest.anchor_segment]
        anchor_seg = x[int(s0 * sr) : int(min(s1, len(x) / sr) * sr)]
    else:
        anchor_seg = x

    abs_seg = np.abs(anchor_seg)
    peak_seg = float(np.max(abs_seg)) if len(abs_seg) else 0.0
    if peak_seg <= 1e-8:
        raise DIValidationError("Anchor segment is silent; cannot calibrate pickup level")
    active = abs_seg[abs_seg >= 0.05 * peak_seg]
    p99 = float(np.percentile(active if len(active) else abs_seg, 99.0))
    target_lin = 10.0 ** (target_peak_db / 20.0)
    gain = target_lin / max(p99, 1e-12)
    trim_db = float(20.0 * np.log10(gain))
    return (x * gain).astype(np.float32), round(trim_db, 3)


def _envelope_xcorr_offset(dry: np.ndarray, wet: np.ndarray, sr: int, max_refine_ms: float) -> int:
    max_lag = int(round(max_refine_ms * sr / 1000.0))
    if max_lag <= 0 or len(dry) <= 2 * max_lag:
        return 0
    decim = 8 if sr >= 24000 else 4
    win_d = max(1, int(0.005 * sr / decim))
    kernel_d = np.ones(win_d, dtype=np.float64) / win_d
    e_dry_c = np.convolve(np.abs(dry[::decim]), kernel_d, mode="same")
    e_wet_c = np.convolve(np.abs(wet[::decim]), kernel_d, mode="same")
    max_lag_c = max(1, (max_lag + decim - 1) // decim)
    corr = signal.correlate(e_wet_c, e_dry_c, mode="full", method="fft")
    lags = signal.correlation_lags(len(e_wet_c), len(e_dry_c), mode="full")
    mask = (lags >= -max_lag_c) & (lags <= max_lag_c)
    sub_corr = corr[mask]
    coarse = int(lags[mask][int(np.argmax(sub_corr))]) * decim if len(sub_corr) else 0

    best_lag = max(-max_lag, min(max_lag, coarse))
    best_dot = -1.0
    sub_step = 4
    ed = np.abs(dry)
    ew = np.abs(wet)
    for lag in range(max(-max_lag, coarse - decim), min(max_lag, coarse + decim) + 1):
        a = ed[: len(ed) - lag : sub_step] if lag >= 0 else ed[-lag::sub_step]
        b = ew[lag::sub_step] if lag >= 0 else ew[: len(ew) + lag : sub_step]
        m = min(len(a), len(b))
        d = float(np.dot(a[:m], b[:m])) if m else -1.0
        if d > best_dot:
            best_dot = d
            best_lag = lag
    return best_lag


def align_rendered_audio(
    dry_mono: np.ndarray,
    wet_audio: np.ndarray,
    sr: int,
    *,
    reported_latency_samples: int = REPORTED_LATENCY_SAMPLES,
    max_refine_ms: float = 15.0,
) -> tuple[np.ndarray, int]:
    """Apply 10 Hz DC-guard HPF, reported latency shift, and +-15ms envelope refinement."""
    dry = np.asarray(dry_mono, dtype=np.float64)
    wet = np.asarray(wet_audio, dtype=np.float64)
    was_1d = wet.ndim == 1
    wet_2d = wet[np.newaxis, :] if was_1d else wet

    sos = signal.butter(2, 10.0 / (0.5 * sr), btype="highpass", output="sos")
    wet_hpf = signal.sosfilt(sos, wet_2d, axis=-1)

    lat = max(0, int(reported_latency_samples))
    if lat > 0 and lat < wet_hpf.shape[1]:
        shifted = np.pad(wet_hpf[:, lat:], ((0, 0), (0, lat)))
    else:
        shifted = wet_hpf

    wet_mono = np.mean(shifted, axis=0)
    refine = _envelope_xcorr_offset(dry, wet_mono, sr, max_refine_ms)
    if refine > 0 and refine < shifted.shape[1]:
        aligned = np.pad(shifted[:, refine:], ((0, 0), (0, refine)))
    elif refine < 0 and (-refine) < shifted.shape[1]:
        aligned = np.pad(shifted[:, : shifted.shape[1] + refine], ((0, 0), (-refine, 0)))
    else:
        aligned = shifted

    total_lag = lat + refine
    out = aligned[0] if was_1d else aligned
    return out.astype(np.float32), total_lag


def manifest_from_dict(data: dict[str, object]) -> DIManifest:
    """Convenience validator for in-memory manifest dicts."""
    return DIManifest.model_validate_json(json.dumps(data))
