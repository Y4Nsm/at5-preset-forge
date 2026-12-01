"""Unit and edge-case tests closing calibrator Stage 1A/1B/1C/2/3 & evaluator branches."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from at5_forge.calibrate import (
    HistoryTracker,
    run_calibration_pipeline,
    run_stage_1a_gain,
    run_stage_1b_gate_bisection,
    run_stage_1c_tone_stack_jacobian,
    run_stage_2_vir_and_eq,
    run_stage_3_wet_rig_audit,
)
from at5_forge.dsp.evaluator import compute_drr_db, compute_lead_gate_cut_db
from at5_forge.dsp.probes import generate_synthetic_di_suite
from at5_forge.ir.blueprint import PresetBlueprint, load_blueprint_yaml
from at5_forge.ir.targets import TargetsSpec
from at5_forge.templates import scaffold_preset_workspace
from tests.fakes.mock_amp import MockDaemonClient
from tests.test_calibrate_offline import _make_rich_inventory


def test_evaluator_helpers_edge_cases() -> None:
    sr = 24000
    assert compute_lead_gate_cut_db(np.zeros(32, dtype=np.float32), sr) == 0.0
    # Sudden gate chop inside active decay > 12 dB
    lead = np.ones(sr * 2, dtype=np.float32) * 0.5
    lead[sr // 2 :] = 0.001
    assert compute_lead_gate_cut_db(lead, sr) > 12.0

    # compute_drr_db fallback when segments missing or silent
    z = np.zeros(sr * 2, dtype=np.float32)
    assert compute_drr_db(z, z, sr, {}) == 12.0
    assert compute_drr_db(z, z, sr, {"chug_isolated": (0.0, 1.0)}) == 12.0
    # Excess wet tail returns bounded finite DRR
    dry = np.zeros(sr * 2, dtype=np.float32)
    dry[int(0.2 * sr) : int(0.24 * sr)] = 0.5
    wet = dry.copy()
    wet[int(0.32 * sr) : int(0.50 * sr)] = 0.1
    drr = compute_drr_db(dry, wet, sr, {"chug_isolated": (0.0, 1.5)})
    assert 0.0 <= drr <= 40.0


def test_stages_skip_rollback_comb_and_stage3_hot_output_trim(tmp_path: Path) -> None:
    sr = 24000
    di_audio, di_segs = generate_synthetic_di_suite(sr=sr)
    inv = _make_rich_inventory()

    ws = tmp_path / "ws"
    scaffold_preset_workspace(ws, "EdgeTone")
    bp = load_blueprint_yaml(ws / "03-at5-blueprint.yaml")
    targets = TargetsSpec.model_validate({"max_warnings": 5, "dry_core": {"cr_eff_min": 1.1}})
    client = MockDaemonClient()

    # Stage 1A / 1B / 1C skip when bindings omitted
    no_bind = PresetBlueprint.model_validate({
        **bp.model_dump(),
        "knob_bindings": {
            "gate_container": "stomp_pre", "gate_slot_index": 5, "gate_threshold_param": "Threshold",
        },
    })
    tracker = HistoryTracker(tmp_path / "hist_skip")
    tracker.record_candidate("init", no_bind, 50.0, 0)

    _, s1a_skip = run_stage_1a_gain(no_bind, targets, inv, client, di_audio, sr, di_segs, tracker)
    assert s1a_skip.skipped is True
    _, s1b_oob = run_stage_1b_gate_bisection(no_bind, targets, inv, client, di_audio, sr, di_segs, tracker)
    assert s1b_oob.skipped is True
    _, s1c_skip = run_stage_1c_tone_stack_jacobian(no_bind, targets, inv, client, di_audio, sr, di_segs, tracker)
    assert s1c_skip.skipped is True

    # Stage 1B unfeasible rollback (impossible silence floor -120 dBFS -> rolls back to best.yaml)
    d_gate = bp.model_dump()
    d_gate["rig"]["stomp_pre"].append({"model": "noise-gate", "bypass": False, "is_wet_fx": False, "params": {"Threshold": -35.0}})
    d_gate["knob_bindings"]["gate_slot_index"] = 1
    d_gate["knob_bindings"]["gate_threshold_param"] = "Threshold"
    bp_gate = PresetBlueprint.model_validate(d_gate)
    t_impos = TargetsSpec.model_validate({"dry_core": {"silence_floor_max_dbfs": -95.0, "cr_eff_min": 1.0}})
    tracker2 = HistoryTracker(tmp_path / "hist_gate")
    tracker2.record_candidate("init", bp_gate, 1.0, 0)
    _, s1b_rb = run_stage_1b_gate_bisection(bp_gate, t_impos, inv, client, di_audio, sr, di_segs, tracker2)
    assert s1b_rb.rolled_back is True

    # Stage 1C rollback when tracker already holds strictly better sentinel loss=0.0
    tracker3 = HistoryTracker(tmp_path / "hist_1c")
    tracker3.record_candidate("perfect", bp, 0.0, 0)
    _, s1c_rb = run_stage_1c_tone_stack_jacobian(bp, targets, inv, client, di_audio, sr, di_segs, tracker3, max_iters=1)
    assert s1c_rb.rolled_back is True
    _, s2_rb = run_stage_2_vir_and_eq(bp, targets, inv, client, di_audio, sr, di_segs, tracker3)
    assert s2_rb.rolled_back is True

    # Stage 3 hot output_level=4.0 forces true_peak_dbtp > -1.0 -> auto-trims output_level!
    d_hot = bp.model_dump()
    d_hot["rig"]["output_level"] = 4.0
    d_hot["rig"]["loop_fx"] = [{"model": "studio-reverb", "bypass": False, "is_wet_fx": True, "params": {"Mix": 25.0}}]
    bp_hot = PresetBlueprint.model_validate(d_hot)
    trimmed_bp, wet_rep, _, s3 = run_stage_3_wet_rig_audit(
        bp_hot, bp_hot, targets, inv, client, di_audio, sr, di_segs,
    )
    assert "output_level_trim" in s3.changes
    assert trimmed_bp.rig.output_level < 4.0
    assert float(wet_rep.metrics["true_peak_dbtp"]) <= targets.wet_rig.true_peak_max_dbtp

    # Invalid blueprint raises ValueError before running calibration pipeline
    bad_bp = PresetBlueprint.model_validate({**bp.model_dump(), "rig": {**bp.model_dump()["rig"], "amp": {"model": "nonexistent-amp"}}})
    with pytest.raises(ValueError, match="Blueprint validation failed"):
        run_calibration_pipeline(bad_bp, targets, inv, client, di_audio=di_audio, di_sr=sr, di_segments=di_segs, out_dir=tmp_path / "bad")

    # HistoryTracker missing best.yaml, get_slot_list invalid container, and compute_calibration_loss penalties
    from at5_forge.calibrate import compute_calibration_loss
    from at5_forge.calibrate.common import get_slot_list

    with pytest.raises(FileNotFoundError):
        HistoryTracker(tmp_path / "empty_hist").rollback_to_best()
    with pytest.raises(ValueError, match="Unknown container"):
        get_slot_list(bp, "no_such_container")
    bad_metrics = {
        "bands_db": {"sub_rumble": -5.0, "ultrasonic_air": -10.0, "fizz_zone": -50.0},
        "dc_offset_dbfs": -20.0,
        "fizz_to_bite_db": 0.0,
        "flub_ratio": 2.5,
        "gate_cliff_detected": True,
        "schroeder_r2": 0.4,
        "lead_max_20ms_drop_db": 20.0,
        "whistle_prominence_db": 15.0,
        "silence_floor_dbfs": -30.0,
        "cr_eff": 10.0,
        "true_peak_dbtp": 2.0,
        "mono_correlation": -0.8,
    }
    assert compute_calibration_loss(bad_metrics, targets) > 1000.0
