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
