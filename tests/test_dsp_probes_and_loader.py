"""Unit tests for procedural DSP probes, Farina IR recovery, DI anchoring, and alignment."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from scipy import signal

from at5_forge.dsp.di_loader import (
    DIValidationError,
    align_rendered_audio,
    anchor_di_by_pickup,
    load_di_manifest,
    validate_user_di,
)
from at5_forge.dsp.probes import (
    extract_farina_ir_and_mag,
    generate_farina_sweep,
    generate_imd_probe,
    generate_silence_canary,
    generate_sine_probe,
    generate_synthetic_di_suite,
)

MANIFEST_PATH = Path(__file__).resolve().parent.parent / "di-suite" / "di-manifest.json"


def test_procedural_probes_and_farina_butterworth_recovery() -> None:
    sr = 44100
    assert len(generate_silence_canary(2.0, sr)) == 88200
    sine = generate_sine_probe(440.0, 0.5, sr, peak_dbfs=-18.0)
    assert np.isclose(np.max(np.abs(sine)), 10.0 ** (-18.0 / 20.0), rtol=1e-3)
    imd = generate_imd_probe(440.0, 550.0, 0.5, sr, peak_dbfs=-12.0)
    assert np.isclose(np.max(np.abs(imd)), 10.0 ** (-12.0 / 20.0), rtol=1e-3)

    sweep, inv = generate_farina_sweep(duration_s=2.0, sr=sr, peak_dbfs=-42.0)
    sos = signal.butter(4, 2500.0 / (0.5 * sr), btype="lowpass", output="sos")
    filtered = signal.sosfilt(sos, sweep)
    _, freqs, mag = extract_farina_ir_and_mag(filtered, inv, sr)
    mag_1k = float(np.median(mag[(freqs >= 900.0) & (freqs <= 1100.0)]))
    mag_5k = float(np.median(mag[(freqs >= 4800.0) & (freqs <= 5200.0)]))
    # 4th-order LPF at 2.5 kHz should attenuate 5 kHz by ~24 dB relative to 1 kHz
    atten_db = 20.0 * np.log10(max(mag_5k, 1e-6) / max(mag_1k, 1e-6))
    assert -28.0 < atten_db < -18.0


def test_di_manifest_pickup_anchor_invariant_to_silence_padding() -> None:
    manifest = load_di_manifest(MANIFEST_PATH)
    assert len(manifest.segments) == 8
    sr = manifest.sample_rate
    di, segs = generate_synthetic_di_suite(sr=sr, tuning_root_hz=manifest.tuning_root_hz)
    assert "power_chord_sustain" in segs

    stats = validate_user_di(di, sr, manifest)
    assert stats["peak_dbfs"] < -0.5

    scaled_a, trim_a = anchor_di_by_pickup(di, sr, manifest, "humbucker_paf")
    # Pad extra 6 seconds of silence at the end — 99th-pct power_chord anchor MUST stay identical!
    di_padded = np.concatenate([di, np.zeros(6 * sr, dtype=np.float32)])
    scaled_b, trim_b = anchor_di_by_pickup(di_padded, sr, manifest, "humbucker_paf")
    assert trim_a == trim_b
    assert np.max(np.abs(scaled_a - scaled_b[: len(scaled_a)])) < 1e-6

    # Reject clipped DI
    bad = di.copy()
    bad[1000] = 1.0
    with pytest.raises(DIValidationError):
        validate_user_di(bad, sr, manifest)


def test_latency_and_onset_alignment_recovers_shift() -> None:
    sr = 44100
    dry, _ = generate_synthetic_di_suite(sr=sr)
    dry_short = dry[: 4 * sr]
    # Simulate 7 reported samples + 4 ms (176 samples) group delay = 183 samples lag
    lag = 7 + 176
    wet = np.pad(dry_short, (lag, 0))[: len(dry_short)]
    wet_2ch = np.stack([wet, wet], axis=0)
    aligned, total_lag = align_rendered_audio(dry_short, wet_2ch, sr, reported_latency_samples=7)
    assert abs(total_lag - lag) <= 44  # within ~1 ms envelope window
    assert aligned.shape == wet_2ch.shape
