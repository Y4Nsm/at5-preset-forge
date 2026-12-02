"""Stage 3 Wet-Rig audit: re-enables time_mod_wet FX, audits DRR, LFO long-window spectrum, mono correlation, and dBTP."""

from __future__ import annotations

from typing import Any

import numpy as np

from at5_forge.calibrate.common import (
    StageResult,
    clone_blueprint,
    compute_calibration_loss,
    get_slot_list,
    restore_original_wet_flags,
)
from at5_forge.calibrate.wet_opt import run_stage_3_wet_opt
from at5_forge.constants import LFO_MIN_INTEGRATION_S
from at5_forge.dsp.evaluator import compute_drr_db, evaluate_preset_via_daemon, extract_segment
from at5_forge.dsp.metrics import compute_8_band_parseval
from at5_forge.dsp.profile_ref import ReferenceProfile
from at5_forge.dsp.reports import DSPReport, GateCheckResult, evaluate_targets
from at5_forge.dsp.wet_features import extract_wet_features
from at5_forge.inventory.models import InventoryDocument
from at5_forge.ir.blueprint import PresetBlueprint
from at5_forge.ir.targets import TargetsSpec
from at5_forge.vst3.daemon import DaemonClient

_DRY_CORE_METRIC_KEYS: tuple[str, ...] = (
    "tau_low_ms",
    "tau_mid_ms",
    "flub_ratio",
    "attack_bloom_db",
    "schroeder_r2",
    "max_15ms_drop_db",
    "gate_cliff_detected",
    "lead_max_20ms_drop_db",
    "cr_eff",
    "thd_pct",
    "even_odd_db",
    "imd_pct",
)


def _has_active_wet_fx(bp: PresetBlueprint) -> bool:
    for cname in ("stomp_pre", "stomp_pre_2", "loop_fx", "rack_post", "rack_master"):
        for slot in get_slot_list(bp, cname):
            if slot.is_wet_fx and not slot.bypass:
                return True
    return False


def _append_drr_check(report: DSPReport, drr_db: float, targets: TargetsSpec) -> DSPReport:
    report.metrics["drr_db"] = drr_db
    passed = targets.wet_rig.drr_min_db <= drr_db <= targets.wet_rig.drr_max_db
    chk = GateCheckResult(
        name="drr_db",
        passed=passed,
        hard=False,
        measured=drr_db,
        limit=f"[{targets.wet_rig.drr_min_db}, {targets.wet_rig.drr_max_db}] dB",
    )
    checks = [*report.checks, chk]
    hard_failures = sum(1 for c in checks if not c.passed and c.hard)
    warnings = sum(1 for c in checks if not c.passed and not c.hard)
    return report.model_copy(
        update={
            "checks": checks,
            "hard_failures": hard_failures,
            "warnings": warnings,
            "passed": hard_failures == 0 and warnings <= targets.max_warnings,
        }
    )


def run_stage_3_wet_rig_audit(
    bp_dry_calibrated: PresetBlueprint,
    original_bp: PresetBlueprint,
    targets: TargetsSpec,
    inventory: InventoryDocument,
    client: DaemonClient,
    di_audio: np.ndarray,
    di_sr: int,
    di_segments: dict[str, tuple[float, float]],
    *,
    dry_audio: np.ndarray | None = None,
    dry_report: DSPReport | None = None,
    allow_unlicensed: bool = False,
    calibrate: bool = False,
    ref_profile: ReferenceProfile | None = None,
    ref_lsd_weight: float = 0.0,
) -> tuple[PresetBlueprint, DSPReport, np.ndarray, StageResult]:
    """Stage 3: Re-enable time_mod_wet FX, optional Wet-FX search, merge Dry-Core checks, verify DRR/LFO/dBTP."""
    wet_bp = restore_original_wet_flags(bp_dry_calibrated, original_bp)
    has_wet = _has_active_wet_fx(wet_bp)
    guide = ref_profile is not None and ref_lsd_weight > 0.0
    evals = 0

    ref_dry = dry_audio
    dry_rep = dry_report
    if has_wet and (ref_dry is None or dry_rep is None or "thd_pct" not in dry_rep.metrics):
        dry_rep, ref_dry = evaluate_preset_via_daemon(
            bp_dry_calibrated, targets, inventory, client,
            di_audio=di_audio, di_sr=di_sr, di_segments=di_segments,
            include_tech_probes=True, dry_bypass_wet=True, allow_unlicensed=allow_unlicensed,
            ref_profile=ref_profile, guide_by_ref=guide,
        )
        evals += 1

    report, wet_audio = evaluate_preset_via_daemon(
        wet_bp, targets, inventory, client,
        di_audio=di_audio, di_sr=di_sr, di_segments=di_segments,
        include_tech_probes=not has_wet, dry_bypass_wet=False, allow_unlicensed=allow_unlicensed,
        ref_profile=ref_profile, guide_by_ref=guide,
    )
    evals += 1
    loss_before = compute_calibration_loss(report.metrics, targets, ref_lsd_weight=ref_lsd_weight)

    changes: dict[str, Any] = {}
    if calibrate and has_wet:
        assert ref_dry is not None
        wet_bp, report, wet_audio, opt_evals, opt_changes = run_stage_3_wet_opt(
            wet_bp, report, wet_audio, ref_dry, targets, inventory, client,
            di_audio, di_sr, di_segments,
            allow_unlicensed=allow_unlicensed, ref_profile=ref_profile, ref_lsd_weight=ref_lsd_weight,
        )
        evals += opt_evals
        changes.update(opt_changes)

    for _ in range(2):
        tp = float(report.metrics.get("true_peak_dbtp", -6.0))
        if tp <= targets.wet_rig.true_peak_max_dbtp:
            break
        margin_db = targets.wet_rig.true_peak_max_dbtp - 0.5 - tp
        scale = 10.0 ** (margin_db / 20.0)
        trimmed = clone_blueprint(wet_bp)
        trimmed.rig.output_level = round(max(0.05, min(4.0, trimmed.rig.output_level * scale)), 3)
        if trimmed.rig.output_level == wet_bp.rig.output_level:
            break
        report, wet_audio = evaluate_preset_via_daemon(
            trimmed, targets, inventory, client,
            di_audio=di_audio, di_sr=di_sr, di_segments=di_segments,
            include_tech_probes=not has_wet, dry_bypass_wet=False, allow_unlicensed=allow_unlicensed,
            ref_profile=ref_profile, guide_by_ref=guide,
        )
        wet_bp = trimmed
        evals += 1
        changes["output_level_trim"] = wet_bp.rig.output_level

    if has_wet:
        assert ref_dry is not None and dry_rep is not None
        merged_metrics = dict(report.metrics)
        for key in _DRY_CORE_METRIC_KEYS:
            if key in dry_rep.metrics:
                merged_metrics[key] = dry_rep.metrics[key]
        merged_metrics["wet_features"] = extract_wet_features(wet_audio, di_sr)

        # Long-window >= 2.5 s spectral average within a single contiguous segment (never cross-bleed segments)
        long_span: tuple[float, float] | None = None
        for seg_name in ("lead_sustain_decay", "power_chord_sustain", "open_complex_chord"):
            seg = di_segments.get(seg_name)
            if seg is not None and (seg[1] - seg[0]) >= LFO_MIN_INTEGRATION_S:
                long_span = seg
                break
        if long_span is not None:
            long_seg = extract_segment(wet_audio, di_sr, long_span)
            if long_seg.shape[-1] >= int(LFO_MIN_INTEGRATION_S * di_sr):
                merged_metrics["wet_long_window_bands_db"] = compute_8_band_parseval(
                    long_seg, di_sr, tuning_root_hz=targets.tuning_root_hz
                )

        report = evaluate_targets(wet_bp.meta.name, merged_metrics, targets)
        drr_db = compute_drr_db(ref_dry, wet_audio, di_sr, di_segments)
        report = _append_drr_check(report, drr_db, targets)
        changes["drr_db"] = drr_db

    loss_after = compute_calibration_loss(report.metrics, targets, ref_lsd_weight=ref_lsd_weight)
    return wet_bp, report, wet_audio, StageResult(
        stage="stage_3_wet_rig",
        improved=loss_after < loss_before - 1e-6,
        loss_before=loss_before,
        loss_after=loss_after,
        evaluations=evals,
        changes=changes,
        detail="Wet FX re-enabled and audited." if has_wet else "No active wet FX slots; audited full rig directly.",
    )
