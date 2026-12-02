"""Tests for advisory reference stem profiler (double-track L/R, LSD invariance, bleed alerts)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import soundfile as sf

from at5_forge.cli.main import main as cli_main
from at5_forge.dsp.profile_ref import compare_to_reference, profile_reference_audio


def test_profile_ref_detects_double_tracking_and_loudness_invariance() -> None:
    sr = 48000
    n = sr * 2
    rng_l = np.random.default_rng(11)
    rng_r = np.random.default_rng(29)
    t = np.arange(n, dtype=np.float64) / sr

    # Decorrelated dual-tracked guitars shaped near 1.2 kHz
    base_l = 0.25 * np.sin(2.0 * np.pi * 220.0 * t) + 0.12 * rng_l.standard_normal(n)
    base_r = 0.25 * np.cos(2.0 * np.pi * 221.3 * t + 1.1) + 0.12 * rng_r.standard_normal(n)
    stereo = np.stack([base_l, base_r], axis=0)

    prof = profile_reference_audio(stereo, sr)
    assert prof.advisory_only is True
    assert prof.double_tracked_detected is True
    assert prof.rho_lr < 0.35
    assert len(prof.envelope_half_oct_db) == 24

    # Scaling amplitude by -14 dB must keep 1/2-oct LSD ~ 0.0 dB
    scaled = stereo * (10.0 ** (-14.0 / 20.0))
    cmp_res = compare_to_reference(scaled, sr, prof)
    assert cmp_res["advisory_only"] is True
    assert cmp_res["lsd_half_oct_db"] < 0.05


def test_profile_ref_bleed_alerts_for_cymbals_and_kick() -> None:
    sr = 48000
    n = sr * 2
    t = np.arange(n, dtype=np.float64) / sr
    bleed = (
        0.20 * np.sin(2.0 * np.pi * 45.0 * t)
        + 0.25 * np.sin(2.0 * np.pi * 800.0 * t)
        + 0.35 * np.sin(2.0 * np.pi * 8500.0 * t)
        + 0.20 * np.sin(2.0 * np.pi * 14000.0 * t)
    )
    prof = profile_reference_audio(bleed, sr)
    joined = " ".join(prof.alerts).lower()
    assert "cymbal" in joined or ">6 khz" in joined
    assert "kick" in joined or "sub_rumble" in joined


def test_profile_ref_cli_emits_json_and_file(tmp_path: Path, capsys: object) -> None:
    sr = 48000
    t = np.arange(sr, dtype=np.float32) / sr
    wav_path = tmp_path / "stem.wav"
    out_json = tmp_path / "ref_profile.json"
    sf.write(str(wav_path), 0.2 * np.sin(2.0 * np.pi * 440.0 * t), sr, subtype="FLOAT")

    rc = cli_main(["profile-ref", str(wav_path), "--out", str(out_json), "--json"])
    assert rc == 0
    assert out_json.is_file()
    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["advisory_only"] is True
    assert len(data["bands_db"]) == 8
    assert "wet_features" in data


def test_wet_features_lfo_band_coherence_rt60_and_masked_lsd() -> None:
    from at5_forge.dsp.profile_ref import compute_masked_ref_lsd
    from at5_forge.dsp.wet_features import (
        compute_band_coherence,
        estimate_lfo_modulation,
        estimate_reverb_tail,
    )

    sr = 24000
    dur = 3.0
    t = np.arange(int(dur * sr), dtype=np.float64) / sr
    # Static centered low + out-of-phase high band -> coherence ~ +1 low, ~ -1 high
    low = 0.3 * np.sin(2.0 * np.pi * 150.0 * t)
    high = 0.25 * np.sin(2.0 * np.pi * 2500.0 * t)
    coh = compute_band_coherence(np.stack([low + high, low - high], axis=0), sr)
    assert coh["low_80_300"] > 0.8 and coh["high_1500_5000"] < -0.8

    # AM-modulated 1.2 kHz tone at 0.8 Hz LFO
    carrier = np.sin(2.0 * np.pi * 1200.0 * t) + 0.5 * np.sin(2.0 * np.pi * 2100.0 * t)
    mod = 1.0 + 0.5 * np.sin(2.0 * np.pi * 0.8 * t)
    lfo = estimate_lfo_modulation(0.25 * carrier * mod, sr)
    assert lfo["lfo_detected"] is True
    assert 0.5 <= float(lfo["lfo_rate_hz"]) <= 1.1

    # Exponential tail decay (~1.2 s RT60)
    rng = np.random.default_rng(3)
    rev_sig = rng.standard_normal(int(2.0 * sr)) * np.exp(-np.arange(int(2.0 * sr)) / (0.18 * sr))
    tail = estimate_reverb_tail(rev_sig, sr)
    assert 0.6 <= tail["rt60_s"] <= 2.0

    # Masked LSD (150-6000 Hz) ignores heavy <100 Hz / >8 kHz bleed on a broadband guitar spectrum
    from scipy import signal

    sos_g = signal.butter(3, [200.0 / (0.5 * sr), 4200.0 / (0.5 * sr)], btype="bandpass", output="sos")
    clean_core = signal.sosfilt(sos_g, rng.standard_normal(int(dur * sr))) * 0.4 + 0.15 * np.sin(2.0 * np.pi * 800.0 * t)
    bleed_sig = clean_core + 0.4 * np.sin(2.0 * np.pi * 50.0 * t) + 0.4 * np.sin(2.0 * np.pi * 9000.0 * t)
    ref_p = profile_reference_audio(clean_core, sr)
    assert compute_masked_ref_lsd(bleed_sig, sr, ref_p) < 1.0
    cmp_full = compare_to_reference(bleed_sig, sr, ref_p)
    assert cmp_full["masked_lsd_150_6k_db"] < cmp_full["lsd_half_oct_db"]
    assert "wet_comparison" in cmp_full
