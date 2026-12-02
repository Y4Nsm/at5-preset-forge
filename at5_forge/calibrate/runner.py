"""Orchestrator for two-pass Dry-Core -> Wet-Rig calibration, reporting, and workspace updates."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import yaml
from pydantic import BaseModel, ConfigDict, Field

from at5_forge.calibrate.common import (
    HistoryTracker,
    StageResult,
    clone_blueprint,
    compute_calibration_loss,
)
from at5_forge.calibrate.dry_core import (
    run_stage_1a_gain,
    run_stage_1b_gate_bisection,
    run_stage_1c_tone_stack_jacobian,
)
from at5_forge.calibrate.vir_and_eq import run_stage_2_vir_and_eq
from at5_forge.calibrate.wet_rig import run_stage_3_wet_rig_audit
from at5_forge.dsp.evaluator import evaluate_preset_via_daemon, extract_segment
from at5_forge.dsp.profile_ref import ReferenceProfile, compare_to_reference
from at5_forge.dsp.reports import (
    DSPReport,
    write_diagnostic_plots,
    write_json_report,
    write_markdown_report,
)
from at5_forge.inventory.models import InventoryDocument
from at5_forge.ir.blueprint import PresetBlueprint
from at5_forge.ir.targets import TargetsSpec
from at5_forge.ir.validator import validate_blueprint
from at5_forge.vst3.daemon import DaemonClient


class CalibrationResult(BaseModel):
    """Structured summary returned by the calibration/auto-test runner."""

    model_config = ConfigDict(extra="forbid")

    preset_name: str
    passed: bool
    hard_failures: int
    warnings: int
    loss_initial: float
    loss_final: float
    calibrated: bool
    stages: list[StageResult] = Field(default_factory=list)
    blueprint: PresetBlueprint
    report: DSPReport
    best_yaml_path: str
    report_json_path: str
    report_md_path: str
    plots_png_path: str
    reference_comparison: dict[str, Any] | None = None


def _append_calibration_log(log_path: Path, result: CalibrationResult) -> None:
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    entry = "\n".join(
        [
            "",
            f"### Run {stamp} — {'PASS' if result.passed else 'FAIL'}",
            f"- **Calibrated:** `{result.calibrated}` | **Hard Failures:** `{result.hard_failures}` | **Warnings:** `{result.warnings}`",
            f"- **Loss:** `{result.loss_initial:.4f}` -> `{result.loss_final:.4f}`",
            f"- **Best Snapshot:** `{Path(result.best_yaml_path).name}`",
        ]
    )
    existing = log_path.read_text(encoding="utf-8") if log_path.is_file() else ""
    log_path.write_text(existing.rstrip() + "\n" + entry + "\n", encoding="utf-8", newline="\n")


def run_calibration_pipeline(
    blueprint: PresetBlueprint,
    targets: TargetsSpec,
    inventory: InventoryDocument,
    client: DaemonClient,
    *,
    di_audio: np.ndarray,
    di_sr: int,
    di_segments: dict[str, tuple[float, float]],
    out_dir: Path,
    calibrate: bool = True,
    allow_unlicensed: bool = False,
    ref_profile: ReferenceProfile | None = None,
    guide_by_ref: bool = False,
    write_blueprint_path: Path | None = None,
    calibration_log_path: Path | None = None,
) -> CalibrationResult:
    """Execute Dry-Core -> Wet-Rig calibration (or audit-only), persist artifacts, and return summary."""
    val = validate_blueprint(blueprint, inventory, allow_unlicensed=allow_unlicensed)
    if not val.ok:
        msgs = "; ".join(f"{e.path}: {e.message}" for e in val.errors)
        raise ValueError(f"Blueprint validation failed before calibration: {msgs}")

    out_dir.mkdir(parents=True, exist_ok=True)
    tracker = HistoryTracker(out_dir / ".forge-history", reset_history=calibrate)
    ref_lsd_weight = 1.5 if (guide_by_ref and ref_profile is not None) else 0.0
    guide = ref_lsd_weight > 0.0

    original_bp = clone_blueprint(blueprint)
    base_rep, base_dry_audio = evaluate_preset_via_daemon(
        original_bp, targets, inventory, client,
        di_audio=di_audio, di_sr=di_sr, di_segments=di_segments,
        include_tech_probes=False, dry_bypass_wet=True, allow_unlicensed=allow_unlicensed,
        ref_profile=ref_profile, guide_by_ref=guide,
    )
    loss_initial = compute_calibration_loss(base_rep.metrics, targets, ref_lsd_weight=ref_lsd_weight)
    tracker.record_candidate("baseline_dry", original_bp, loss_initial, base_rep.hard_failures)

    stages: list[StageResult] = []
    cur_bp = clone_blueprint(original_bp)

    if calibrate:
        cur_bp, s1a = run_stage_1a_gain(
            cur_bp, targets, inventory, client, di_audio, di_sr, di_segments, tracker,
            allow_unlicensed=allow_unlicensed, ref_profile=ref_profile, ref_lsd_weight=ref_lsd_weight,
        )
        stages.append(s1a)
        cur_bp, s1b = run_stage_1b_gate_bisection(
            cur_bp, targets, inventory, client, di_audio, di_sr, di_segments, tracker, allow_unlicensed=allow_unlicensed
        )
        stages.append(s1b)
        cur_bp, s1c = run_stage_1c_tone_stack_jacobian(
            cur_bp, targets, inventory, client, di_audio, di_sr, di_segments, tracker,
            allow_unlicensed=allow_unlicensed, ref_profile=ref_profile, ref_lsd_weight=ref_lsd_weight,
        )
        stages.append(s1c)
        cur_bp, s2 = run_stage_2_vir_and_eq(
            cur_bp, targets, inventory, client, di_audio, di_sr, di_segments, tracker,
            allow_unlicensed=allow_unlicensed, ref_profile=ref_profile, ref_lsd_weight=ref_lsd_weight,
        )
        stages.append(s2)

        final_dry_audio: np.ndarray | None = None
    else:
        final_dry_audio = base_dry_audio

    final_bp, final_report, final_audio, s3 = run_stage_3_wet_rig_audit(
        cur_bp,
        original_bp,
        targets,
        inventory,
        client,
        di_audio,
        di_sr,
        di_segments,
        dry_audio=final_dry_audio,
        allow_unlicensed=allow_unlicensed,
        calibrate=calibrate,
        ref_profile=ref_profile,
        ref_lsd_weight=ref_lsd_weight,
    )
    stages.append(s3)

    loss_final = compute_calibration_loss(final_report.metrics, targets, ref_lsd_weight=ref_lsd_weight)
    tracker.record_candidate("final_wet", final_bp, loss_final, final_report.hard_failures)

    ref_cmp: dict[str, Any] | None = None
    if ref_profile is not None:
        ref_seg_name = "open_complex_chord" if (targets.preset_class == "clean" and "open_complex_chord" in di_segments) else "power_chord_sustain"
        ref_slice = extract_segment(final_audio, di_sr, di_segments[ref_seg_name]) if ref_seg_name in di_segments else final_audio
        ref_cmp = compare_to_reference(
            ref_slice, di_sr, ref_profile, tuning_root_hz=targets.tuning_root_hz
        )
        final_report.metrics["reference_comparison"] = ref_cmp

    json_path = write_json_report(final_report, out_dir / "test-report.json")
    md_path = write_markdown_report(final_report, out_dir / "test-report.md")
    png_path = write_diagnostic_plots(final_report, final_audio, di_sr, out_dir / "diagnostic-plots.png")

    if write_blueprint_path is not None:
        write_blueprint_path.write_text(
            yaml.safe_dump(final_bp.model_dump(), sort_keys=False, allow_unicode=True),
            encoding="utf-8",
            newline="\n",
        )

    res = CalibrationResult(
        preset_name=final_bp.meta.name,
        passed=final_report.passed,
        hard_failures=final_report.hard_failures,
        warnings=final_report.warnings,
        loss_initial=loss_initial,
        loss_final=loss_final,
        calibrated=calibrate,
        stages=stages,
        blueprint=final_bp,
        report=final_report,
        best_yaml_path=str(tracker.best_yaml_path),
        report_json_path=str(json_path),
        report_md_path=str(md_path),
        plots_png_path=str(png_path),
        reference_comparison=ref_cmp,
    )
    if calibration_log_path is not None:
        _append_calibration_log(calibration_log_path, res)
    return res
