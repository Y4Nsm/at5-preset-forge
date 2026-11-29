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
from at5_forge.constants import LFO_MIN_INTEGRATION_S
from at5_forge.dsp.evaluator import compute_drr_db, evaluate_preset_via_daemon, extract_segment
from at5_forge.dsp.metrics import compute_8_band_parseval
from at5_forge.dsp.reports import DSPReport, GateCheckResult
from at5_forge.inventory.models import InventoryDocument
from at5_forge.ir.blueprint import PresetBlueprint
from at5_forge.ir.targets import TargetsSpec
from at5_forge.vst3.daemon import DaemonClient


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
    allow_unlicensed: bool = False,
) -> tuple[PresetBlueprint, DSPReport, np.ndarray, StageResult]:
    """Stage 3: Re-enable time_mod_wet FX, verify DRR / LFO / mono_corr / dBTP, trim output headroom if hot."""
    wet_bp = restore_original_wet_flags(bp_dry_calibrated, original_bp)
    evals = 0

    ref_dry = dry_audio
    if ref_dry is None:
        _, ref_dry = evaluate_preset_via_daemon(
            bp_dry_calibrated, targets, inventory, client,
            di_audio=di_audio, di_sr=di_sr, di_segments=di_segments,
            include_tech_probes=False, dry_bypass_wet=True, allow_unlicensed=allow_unlicensed,
        )
        evals += 1

    report, wet_audio = evaluate_preset_via_daemon(
        wet_bp, targets, inventory, client,
        di_audio=di_audio, di_sr=di_sr, di_segments=di_segments,
        include_tech_probes=True, dry_bypass_wet=False, allow_unlicensed=allow_unlicensed,
    )
    evals += 1
    loss_before = compute_calibration_loss(report.metrics, targets)

    changes: dict[str, Any] = {}
    tp = float(report.metrics.get("true_peak_dbtp", -6.0))
    if tp > targets.wet_rig.true_peak_max_dbtp:
        margin_db = targets.wet_rig.true_peak_max_dbtp - 0.5 - tp
        scale = 10.0 ** (margin_db / 20.0)
        trimmed = clone_blueprint(wet_bp)
        trimmed.rig.output_level = round(max(0.1, min(4.0, trimmed.rig.output_level * scale)), 3)
        report_trim, audio_trim = evaluate_preset_via_daemon(
            trimmed, targets, inventory, client,
            di_audio=di_audio, di_sr=di_sr, di_segments=di_segments,
            include_tech_probes=True, dry_bypass_wet=False, allow_unlicensed=allow_unlicensed,
        )
        evals += 1
        wet_bp, report, wet_audio = trimmed, report_trim, audio_trim
        changes["output_level_trim"] = wet_bp.rig.output_level

    has_wet = _has_active_wet_fx(wet_bp)
    if has_wet:
        drr_db = compute_drr_db(ref_dry, wet_audio, di_sr, di_segments)
        report = _append_drr_check(report, drr_db, targets)
        changes["drr_db"] = drr_db

        # Long-window >= 2.5 s spectral average for free-running LFO modulation FX
        pc_start = di_segments["power_chord_sustain"][0]
        long_end = min(wet_audio.shape[-1] / di_sr, pc_start + max(LFO_MIN_INTEGRATION_S, 3.0))
        long_seg = extract_segment(wet_audio, di_sr, (pc_start, long_end))
        if long_seg.shape[-1] >= int(LFO_MIN_INTEGRATION_S * di_sr):
            report.metrics["wet_long_window_bands_db"] = compute_8_band_parseval(
                long_seg, di_sr, tuning_root_hz=targets.tuning_root_hz
            )

    loss_after = compute_calibration_loss(report.metrics, targets)
    return wet_bp, report, wet_audio, StageResult(
        stage="stage_3_wet_rig",
        improved=loss_after < loss_before - 1e-6,
        loss_before=loss_before,
        loss_after=loss_after,
        evaluations=evals,
        changes=changes,
        detail="Wet FX re-enabled and audited." if has_wet else "No active wet FX slots; audited full rig directly.",
    )
