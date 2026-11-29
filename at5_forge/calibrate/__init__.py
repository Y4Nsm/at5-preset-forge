"""Automated two-pass Dry-Core -> Wet-Rig calibrator package."""

from __future__ import annotations

from at5_forge.calibrate.common import HistoryTracker, StageResult, compute_calibration_loss
from at5_forge.calibrate.dry_core import (
    run_stage_1a_gain,
    run_stage_1b_gate_bisection,
    run_stage_1c_tone_stack_jacobian,
)
from at5_forge.calibrate.runner import CalibrationResult, run_calibration_pipeline
from at5_forge.calibrate.vir_and_eq import run_stage_2_vir_and_eq
from at5_forge.calibrate.wet_rig import run_stage_3_wet_rig_audit

__all__ = [
    "CalibrationResult",
    "HistoryTracker",
    "StageResult",
    "compute_calibration_loss",
    "run_calibration_pipeline",
    "run_stage_1a_gain",
    "run_stage_1b_gate_bisection",
    "run_stage_1c_tone_stack_jacobian",
    "run_stage_2_vir_and_eq",
    "run_stage_3_wet_rig_audit",
]
