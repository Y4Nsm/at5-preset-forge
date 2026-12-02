"""Tests for Parseval 8-band energy, Fizz-to-Bite, Bessel Gate-Cliff, de-cabbed THD, and reports."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from scipy import signal

from at5_forge.codec.raw_state import inject_preset_into_raw_state
from at5_forge.compiler.compile_at5p import compile_blueprint_to_xml
from at5_forge.dsp.metrics import (
    compute_8_band_parseval,
    compute_cepstrum_comb_delta,
    compute_chug_tightness,
    compute_dc_offset_dbfs,
    compute_fizz_and_whistle,
    compute_mono_correlation,
    compute_true_peak_dbtp,
)
from at5_forge.dsp.nonlinear import (
    compute_cr_eff,
    compute_imd,
    compute_schroeder_t15_ms,
    compute_thd_and_even_odd,
    compute_wiener_flatness,
)
from at5_forge.dsp.probes import (
    extract_farina_ir_and_mag,
    generate_farina_sweep,
    generate_imd_probe,
    generate_sine_probe,
    generate_synthetic_di_suite,
)
from at5_forge.dsp.reports import (
    evaluate_targets,
    write_diagnostic_plots,
    write_json_report,
    write_markdown_report,
)
from at5_forge.ir.blueprint import PresetBlueprint, load_blueprint_yaml
from at5_forge.ir.targets import load_targets_yaml
from at5_forge.templates import scaffold_preset_workspace
from tests.fakes.mock_amp import MockPluginEngine
from tests.test_ir_and_validator import _make_sample_inventory


def test_8_band_parseval_energy_conservation_and_drop_tuning() -> None:
    sr = 48000
    rng = np.random.default_rng(7)
    white = rng.standard_normal(sr).astype(np.float64) * 0.1
    bands = compute_8_band_parseval(white, sr, tuning_root_hz=82.41)
    lin_sum = sum(10.0 ** (db / 10.0) for db in bands.values())
    assert 0.98 <= lin_sum <= 1.02

    drop_bands = compute_8_band_parseval(white, sr, tuning_root_hz=55.0)
    assert drop_bands["sub_rumble"] < bands["sub_rumble"]


def test_fizz_whistle_and_bypassed_cab_ultrasonic_alert(tmp_path: Path, synthetic_raw_state: bytes) -> None:
    sr = 44100
    scaffold_preset_workspace(tmp_path / "ws", "CabTest")
    bp = load_blueprint_yaml(tmp_path / "ws" / "03-at5-blueprint.yaml")
    inv = _make_sample_inventory()
    xml_cab_on = compile_blueprint_to_xml(bp, inv)

    bp_dict = bp.model_dump()
    bp_dict["rig"]["cab"]["bypass"] = True  # Bypass cab -> ultrasonic aliasing!
    bp_dict["rig"]["amp"]["params"]["PreAmp_JCM800AT4"] = 9.0
    bp_bypass = PresetBlueprint.model_validate(bp_dict)
    xml_bypass = compile_blueprint_to_xml(bp_bypass, inv)

    # High-harmonic 2.5 kHz + 4.1 kHz input driven into nonlinear amp produces >11 kHz energy when cab is bypassed
    t = np.arange(sr, dtype=np.float32) / sr
    bright_in = (0.35 * np.sin(2.0 * np.pi * 2500.0 * t) + 0.35 * np.sin(2.0 * np.pi * 4100.0 * t)).astype(np.float32)
    buf = np.stack([bright_in, bright_in], axis=0)

    engine = MockPluginEngine()
    engine.raw_state = inject_preset_into_raw_state(synthetic_raw_state, xml_cab_on, preset_name="ActiveCab")
    out_on = engine(buf, sr, reset=True)
    bands_on = compute_8_band_parseval(out_on, sr)
    assert bands_on["ultrasonic_air"] < -32.0

    engine.raw_state = inject_preset_into_raw_state(synthetic_raw_state, xml_bypass, preset_name="BypassCab")
    out_bypass = engine(buf, sr, reset=True)
    bands_bypass = compute_8_band_parseval(out_bypass, sr)
    assert bands_bypass["ultrasonic_air"] > -32.0

    # Whistle prominence check on pure 4 kHz resonance vs clean harmonic chord
    sig = 0.05 * np.random.default_rng(1).standard_normal(sr) + 0.4 * np.sin(2.0 * np.pi * 4200.0 * t)
    fw = compute_fizz_and_whistle(sig, sr)
    assert fw["whistle_prominence_db"] > 6.0

    # Smooth shaped broadband spectrum + musical notes should not false-trigger cab whistle
    rng_w = np.random.default_rng(9)
    sos_cab = signal.butter(2, [120.0 / (0.5 * sr), 4200.0 / (0.5 * sr)], btype="bandpass", output="sos")
    broad = signal.sosfilt(sos_cab, rng_w.standard_normal(sr)) * 0.25
    chord = broad + 0.04 * np.sin(2.0 * np.pi * 110.0 * t) + 0.03 * np.sin(2.0 * np.pi * 220.0 * t)
    fw_clean = compute_fizz_and_whistle(chord, sr)
    assert fw_clean["whistle_prominence_db"] <= 6.0


def test_bessel_schroeder_gate_cliff_detector_triggers_on_hard_gate() -> None:
    sr = 48000
    di, segs = generate_synthetic_di_suite(sr=sr)
    chug = di[int(segs["chug_isolated"][0] * sr) : int(segs["chug_isolated"][1] * sr)]

    clean_res = compute_chug_tightness(chug, sr, tuning_root_hz=82.41)
    assert clean_res["gate_cliff_detected"] is False
    assert float(clean_res["schroeder_r2"]) >= 0.85

    # Artificially slam gate mid-decay across every isolated hit -> MUST trigger Gate-Cliff
    slammed = chug.copy()
    t_hits = [int((0.1 + i * 0.8 + 0.055) * sr) for i in range(4)]
    for idx in t_hits:
        slammed[idx : idx + int(0.30 * sr)] = 0.0
    cliff_res = compute_chug_tightness(slammed, sr, tuning_root_hz=82.41)
    assert cliff_res["gate_cliff_detected"] is True


def test_nonlinear_metrics_cepstrum_and_reports(tmp_path: Path) -> None:
    sr = 44100
    engine = MockPluginEngine()

    # Farina de-cabbing on MockPluginEngine
    sweep, inv = generate_farina_sweep(duration_s=2.0, sr=sr, peak_dbfs=-42.0)
    out_sw = engine(np.stack([sweep, sweep], axis=0), sr, reset=True)[0]
    _, f_freqs, f_mag = extract_farina_ir_and_mag(out_sw, inv, sr)

    sine = generate_sine_probe(440.0, 1.0, sr, peak_dbfs=-6.0)
    out_sine = engine(np.stack([sine, sine], axis=0), sr, reset=True)[0]
    thd = compute_thd_and_even_odd(out_sine, sr, fund_hz=440.0, farina_freqs=f_freqs, farina_mag=f_mag)
    assert thd["thd_pct"] > 0.5

    imd_in = generate_imd_probe(440.0, 550.0, 1.0, sr, peak_dbfs=-6.0)
    out_imd = engine(np.stack([imd_in, imd_in], axis=0), sr, reset=True)[0]
    assert compute_imd(out_imd, sr) > 0.1

    soft_in = generate_sine_probe(220.0, 0.5, sr, peak_dbfs=-24.0)
    hard_in = generate_sine_probe(220.0, 0.5, sr, peak_dbfs=-6.0)
    soft_out = engine(np.stack([soft_in, soft_in], axis=0), sr, reset=True)[0]
    hard_out = engine(np.stack([hard_in, hard_in], axis=0), sr, reset=True)[0]
    assert compute_cr_eff(soft_in, hard_in, soft_out, hard_out) > 1.2

    # Direct nonlinear.py edge checks (flatness, schroeder short/zero, compressed CR_eff)
    assert compute_wiener_flatness(np.zeros(8, dtype=np.float32), sr) == 0.0
    assert compute_wiener_flatness(np.zeros(1024, dtype=np.float32), sr) == 0.0
    assert compute_wiener_flatness(sine, sr) < 0.2
    assert compute_wiener_flatness(np.random.default_rng(9).standard_normal(4096).astype(np.float32), sr) > 0.4
    assert compute_schroeder_t15_ms(np.zeros(4), sr) == (0.0, 0.0)
    assert compute_schroeder_t15_ms(np.zeros(256), sr) == (0.0, 0.0)
    imp = np.zeros(256, dtype=np.float64)
    imp[10] = 1.0
    assert compute_schroeder_t15_ms(imp, sr)[1] <= 0.5
    assert compute_cr_eff(soft_in, hard_in, np.ones(100) * 0.1, np.ones(100) * 0.1) >= 1.0

    # Comb cepstrum relative delta
    noise = np.random.default_rng(5).standard_normal(sr // 2).astype(np.float64) * 0.1
    comb = noise + 0.8 * np.pad(noise, (22, 0))[: len(noise)]  # 0.5 ms comb delay
    base_c = compute_cepstrum_comb_delta(noise, sr)
    comb_c = compute_cepstrum_comb_delta(comb, sr, baseline_peak=base_c["cepstrum_peak"])
    assert comb_c["cepstrum_delta"] > 0.05

    # Target evaluation + JSON/MD/PNG reports
    ws = tmp_path / "ws"
    scaffold_preset_workspace(ws, "RepTest")
    targets = load_targets_yaml(ws / "02-spec-targets.yaml")
    metrics = {
        "bands_db": compute_8_band_parseval(hard_out, sr),
        "dc_offset_dbfs": compute_dc_offset_dbfs(hard_out),
        "fizz_to_bite_db": -10.0,
        "whistle_prominence_db": 2.0,
        "flub_ratio": 1.1,
        "gate_cliff_detected": False,
        "schroeder_r2": 0.96,
        "cr_eff": 2.4,
        "true_peak_dbtp": compute_true_peak_dbtp(hard_out, sr),
        "mono_correlation": compute_mono_correlation(np.stack([hard_out, hard_out], axis=0)),
    }
    report = evaluate_targets("RepTest", metrics, targets)
    j_p = write_json_report(report, tmp_path / "test-report.json")
    m_p = write_markdown_report(report, tmp_path / "test-report.md")
    p_p = write_diagnostic_plots(report, hard_out, sr, tmp_path / "diagnostic-plots.png")
    assert j_p.is_file() and m_p.is_file() and p_p.is_file() and p_p.stat().st_size > 1000

    # Stereo L/R power-spectrum averaging avoids mono-sum cancellation & reports whistle_freq_hz
    t_s = np.arange(sr, dtype=np.float64) / sr
    tone = 0.3 * np.sin(2.0 * np.pi * 3500.0 * t_s)
    anti = np.stack([tone, -tone], axis=0)
    fw_stereo = compute_fizz_and_whistle(anti, sr)
    assert fw_stereo["whistle_prominence_db"] > 6.0
    assert 3400.0 <= fw_stereo["whistle_freq_hz"] <= 3600.0
    bands_stereo = compute_8_band_parseval(anti, sr)
    assert bands_stereo["presence_bite"] > -3.0

    # Reports enforce lead_max_20ms_drop_db (hard) and silence_floor_dbfs (soft), plus whistle freq detail
    rep_fail = evaluate_targets(
        "GateFail",
        {**metrics, "whistle_prominence_db": 8.0, "whistle_freq_hz": 3515.6, "lead_max_20ms_drop_db": 13.5, "silence_floor_dbfs": -40.0},
        targets,
    )
    assert rep_fail.passed is False
    assert rep_fail.hard_failures == 1
    assert any(c.name == "lead_max_20ms_drop_db" and not c.passed and c.hard for c in rep_fail.checks)
    assert any(c.name == "silence_floor_dbfs" and not c.passed and not c.hard for c in rep_fail.checks)
    assert any(c.name == "whistle_prominence_db" and "3515.6 Hz" in c.detail for c in rep_fail.checks)

    # compute_lead_gate_cut_db ignores initial 45 ms pick transient and dry-DI end-of-note cutoff,
    # while catching genuine mid-sustain gate slams
    from at5_forge.dsp.evaluator import compute_lead_gate_cut_db

    transient_only = np.full(sr, 0.05, dtype=np.float32)
    transient_only[: int(0.015 * sr)] = 0.8
    assert compute_lead_gate_cut_db(transient_only, sr) < 12.0

    t_lead = np.arange(int(3.5 * sr), dtype=np.float64) / sr
    dry_lead = (0.4 * np.exp(-t_lead / 0.9) * np.sin(2.0 * np.pi * 329.6 * t_lead)).astype(np.float32)
    dry_lead[int(3.3 * sr) :] = 0.0
    comp_wet = np.where(np.arange(len(dry_lead)) < int(3.3 * sr), 0.25 * np.sin(2.0 * np.pi * 329.6 * t_lead), 0.0).astype(np.float32)
    assert compute_lead_gate_cut_db(comp_wet, sr, ref_di=dry_lead) < 12.0
    slammed_wet = comp_wet.copy()
    slammed_wet[int(1.2 * sr) :] = 0.0
    assert compute_lead_gate_cut_db(slammed_wet, sr, ref_di=dry_lead) > 12.0

    # HistoryTracker cleans stale iter_*.yaml files and get_param_bounds widens sparse corpus obs
    from at5_forge.calibrate.common import HistoryTracker, get_param_bounds
    from at5_forge.inventory.models import GearItem, InventoryDocument, ParamSpec

    hdir = tmp_path / "hist_clean"
    hdir.mkdir()
    (hdir / "iter_099_stale.yaml").write_text("stale: true\n", encoding="utf-8")
    HistoryTracker(hdir)
    assert not (hdir / "iter_099_stale.yaml").exists()

    sparse_inv = InventoryDocument(
        generated_at="2026-12-01T00:00:00Z",
        items={
            "twin": GearItem(
                slug="twin",
                display_name="Twin",
                category="amp",
                guid="00000000-0000-0000-0000-000000000001",
                params={
                    "Bass": ParamSpec(key="Bass", min_val=5.37, max_val=7.55, observed_values=["5.37", "6.1", "7.55"]),
                    "Bright": ParamSpec(key="Bright", value_type="bool", min_val=0.0, max_val=1.0, observed_values=["0", "1"]),
                    "Norm": ParamSpec(key="Norm", value_type="float", min_val=0.2, max_val=0.8, observed_values=["0.2", "0.8"]),
                    "Reverb": ParamSpec(key="Reverb", value_type="float", min_val=1.0, max_val=2.8, observed_values=["1", "2.8"]),
                },
            )
        },
    )
    assert get_param_bounds(sparse_inv, "twin", "Bass") == (0.0, 10.0)
    assert get_param_bounds(sparse_inv, "twin", "Bright") == (0.0, 1.0)
    assert get_param_bounds(sparse_inv, "twin", "Norm") == (0.2, 0.8)
    assert get_param_bounds(sparse_inv, "twin", "Reverb") == (1.0, 10.0)

    # Markdown report prints chk.detail and reference_comparison
    rep_detail = evaluate_targets(
        "RefReport",
        {
            **metrics,
            "whistle_prominence_db": 8.0,
            "whistle_freq_hz": 3515.6,
            "reference_comparison": {
                "advisory_only": True,
                "lsd_half_oct_db": 2.34,
                "double_tracked_detected": False,
                "rho_lr_ref": 0.9,
                "band_deltas_db": {"mid_bark": 1.2},
                "alerts": [],
            },
        },
        targets,
    )
    md_out = write_markdown_report(rep_detail, tmp_path / "detail-report.md").read_text(encoding="utf-8")
    assert "@ 3515.6 Hz" in md_out and "Reference Stem Comparison" in md_out and "2.34" in md_out

    # profile_ref averages L/R power even when rho_lr >= 0.35 (correlated stereo chorus)
    from at5_forge.dsp.profile_ref import profile_reference_audio

    t_pr = np.arange(sr, dtype=np.float64) / sr
    s_base = 0.2 * np.sin(2.0 * np.pi * 440.0 * t_pr)
    s_3500 = 0.25 * np.sin(2.0 * np.pi * 3500.0 * t_pr)
    stereo_chorus = np.stack([s_base + s_3500, s_base - s_3500], axis=0)  # rho_lr approx -0.22 -> test correlated:
    s_corr = np.stack([0.4 * s_base + 0.15 * s_3500, 0.4 * s_base - 0.15 * s_3500], axis=0)
    prof_corr = profile_reference_audio(s_corr, sr)
    assert prof_corr.rho_lr >= 0.35 and prof_corr.bands_db["presence_bite"] > -20.0
    _ = stereo_chorus
    _ = signal
