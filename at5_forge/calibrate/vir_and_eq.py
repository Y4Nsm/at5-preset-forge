"""Dry-Core Stage 2 calibration: coarse-fine VIR mic grid, cepstral comb check, and bounded post-EQ."""

from __future__ import annotations

from typing import Any

import numpy as np

from at5_forge.calibrate.common import (
    HistoryTracker,
    StageResult,
    clone_blueprint,
    compute_calibration_loss,
    is_better_candidate,
)
from at5_forge.calibrate.post_eq import run_post_eq_trials, summarize_eq_changes
from at5_forge.compiler.compile_at5p import compile_blueprint_to_xml
from at5_forge.constants import VIR_ANGLE_DISCRETE_VALUES, VIR_COARSE_STEP
from at5_forge.dsp.evaluator import bypass_wet_slots, evaluate_preset_via_daemon, extract_segment
from at5_forge.dsp.metrics import compute_cepstrum_comb_delta
from at5_forge.dsp.profile_ref import ReferenceProfile
from at5_forge.inventory.models import InventoryDocument
from at5_forge.ir.blueprint import PresetBlueprint
from at5_forge.ir.targets import TargetsSpec
from at5_forge.vst3.daemon import DaemonClient


def _clamp_vir(bp: PresetBlueprint) -> None:
    m0 = bp.rig.cab.mic_0
    m0.x_axis = round(max(-1.0, min(1.0, m0.x_axis)), 3)
    m0.y_axis = round(max(-1.0, min(1.0, m0.y_axis)), 3)
    m0.distance = round(max(0.0, min(1.0, m0.distance)), 3)


def run_stage_2_vir_and_eq(
    bp: PresetBlueprint,
    targets: TargetsSpec,
    inventory: InventoryDocument,
    client: DaemonClient,
    di_audio: np.ndarray,
    di_sr: int,
    di_segments: dict[str, tuple[float, float]],
    tracker: HistoryTracker,
    *,
    allow_unlicensed: bool = False,
    ref_profile: ReferenceProfile | None = None,
    ref_lsd_weight: float = 0.0,
) -> tuple[PresetBlueprint, StageResult]:
    """Stage 2: Coarse-fine VIR mic placement (>= 0.06 quantum), dual-mic cepstrum check, bounded post-EQ."""
    guide = ref_profile is not None and ref_lsd_weight > 0.0
    loss_before = tracker.best_loss
    hf_before = tracker.best_hard_failures
    evals = 0
    best_cand = clone_blueprint(bp)

    # 9-point structured grid over (Mic0XAxis, Mic0Distance) plus current placement
    grid_pts: list[tuple[float, float]] = [(round(bp.rig.cab.mic_0.x_axis, 3), round(bp.rig.cab.mic_0.distance, 3))]
    for x in (-0.36, 0.0, 0.36):
        for d in (0.0, 0.18, 0.42):
            if (x, d) not in grid_pts:
                grid_pts.append((x, d))

    for x, d in grid_pts[:10]:
        cand = clone_blueprint(best_cand)
        cand.rig.cab.mic_0.x_axis = x
        cand.rig.cab.mic_0.distance = d
        rep, _ = evaluate_preset_via_daemon(
            cand, targets, inventory, client,
            di_audio=di_audio, di_sr=di_sr, di_segments=di_segments,
            include_tech_probes=False, dry_bypass_wet=True, allow_unlicensed=allow_unlicensed,
            ref_profile=ref_profile, guide_by_ref=guide,
        )
        evals += 1
        c_loss = compute_calibration_loss(rep.metrics, targets, ref_lsd_weight=ref_lsd_weight)
        if tracker.record_candidate("stage_2_vir_coarse", cand, c_loss, rep.hard_failures):
            best_cand = cand

    # Pattern search refinement using VIR_COARSE_STEP (0.06) + discrete angle {0, 1}
    step = VIR_COARSE_STEP
    neighbors: list[tuple[float, float, float, int]] = [
        (-step, 0.0, 0.0, best_cand.rig.cab.mic_0.angle),
        (step, 0.0, 0.0, best_cand.rig.cab.mic_0.angle),
        (0.0, -step, 0.0, best_cand.rig.cab.mic_0.angle),
        (0.0, step, 0.0, best_cand.rig.cab.mic_0.angle),
        (0.0, 0.0, -step, best_cand.rig.cab.mic_0.angle),
        (0.0, 0.0, step, best_cand.rig.cab.mic_0.angle),
        (0.0, 0.0, 0.0, VIR_ANGLE_DISCRETE_VALUES[1] if best_cand.rig.cab.mic_0.angle == 0 else VIR_ANGLE_DISCRETE_VALUES[0]),
    ]
    anchor = clone_blueprint(best_cand)
    for dx, dy, dd, ang in neighbors:
        cand = clone_blueprint(anchor)
        cand.rig.cab.mic_0.x_axis += dx
        cand.rig.cab.mic_0.y_axis += dy
        cand.rig.cab.mic_0.distance += dd
        cand.rig.cab.mic_0.angle = 1 if ang == 1 else 0
        _clamp_vir(cand)
        rep, _ = evaluate_preset_via_daemon(
            cand, targets, inventory, client,
            di_audio=di_audio, di_sr=di_sr, di_segments=di_segments,
            include_tech_probes=False, dry_bypass_wet=True, allow_unlicensed=allow_unlicensed,
            ref_profile=ref_profile, guide_by_ref=guide,
        )
        evals += 1
        c_loss = compute_calibration_loss(rep.metrics, targets, ref_lsd_weight=ref_lsd_weight)
        if tracker.record_candidate("stage_2_vir_fine", cand, c_loss, rep.hard_failures):
            best_cand = cand

    # Dual-mic cepstral comb-filter co-optimization if Mic1 active (> -40 dB)
    m1 = best_cand.rig.cab.mic_1
    cepstrum_info: dict[str, Any] = {}
    if m1 is not None and m1.enabled and not m1.mute and m1.level_db > -40.0:
        pc_span = di_segments.get("power_chord_sustain") or next(iter(di_segments.values()))
        pc_clip = extract_segment(di_audio, di_sr, pc_span)
        single_mic = bypass_wet_slots(best_cand)
        assert single_mic.rig.cab.mic_1 is not None
        single_mic.rig.cab.mic_1.mute = True
        xml_ref = compile_blueprint_to_xml(single_mic, inventory, allow_unlicensed=allow_unlicensed)
        aud_ref, _ = client.render_array(xml_ref, pc_clip, di_sr, preset_name=single_mic.meta.name)
        base_ceps = compute_cepstrum_comb_delta(aud_ref, di_sr)["cepstrum_peak"]

        base_d1 = m1.distance
        for ph in (False, True):
            for dd in (0.0, VIR_COARSE_STEP):
                cand = clone_blueprint(best_cand)
                assert cand.rig.cab.mic_1 is not None
                cand.rig.cab.mic_1.phase_invert = ph
                cand.rig.cab.mic_1.distance = round(min(1.0, max(0.0, base_d1 + dd)), 3)
                rep, aud = evaluate_preset_via_daemon(
                    cand, targets, inventory, client,
                    di_audio=di_audio, di_sr=di_sr, di_segments=di_segments,
                    include_tech_probes=False, dry_bypass_wet=True, allow_unlicensed=allow_unlicensed,
                    ref_profile=ref_profile, guide_by_ref=guide,
                )
                evals += 1
                ceps = compute_cepstrum_comb_delta(extract_segment(aud, di_sr, pc_span), di_sr, baseline_peak=base_ceps)
                comb_pen = 200.0 * max(0.0, ceps["cepstrum_delta"] - 0.08)
                c_loss = compute_calibration_loss(rep.metrics, targets, ref_lsd_weight=ref_lsd_weight) + comb_pen
                if tracker.record_candidate("stage_2_dual_mic", cand, c_loss, rep.hard_failures):
                    best_cand = cand
                    cepstrum_info = ceps

    best_cand, eq_evals = run_post_eq_trials(
        best_cand,
        targets,
        inventory,
        client,
        di_audio,
        di_sr,
        di_segments,
        tracker,
        allow_unlicensed=allow_unlicensed,
        ref_profile=ref_profile,
        ref_lsd_weight=ref_lsd_weight,
    )
    evals += eq_evals

    improved = is_better_candidate(tracker.best_hard_failures, tracker.best_loss, hf_before, loss_before)
    final_bp = best_cand if improved else tracker.rollback_to_best()
    return final_bp, StageResult(
        stage="stage_2_vir_eq",
        improved=improved,
        rolled_back=not improved,
        loss_before=loss_before,
        loss_after=tracker.best_loss,
        evaluations=evals,
        changes={
            "mic0_x": final_bp.rig.cab.mic_0.x_axis,
            "mic0_y": final_bp.rig.cab.mic_0.y_axis,
            "mic0_dist": final_bp.rig.cab.mic_0.distance,
            "mic0_angle": final_bp.rig.cab.mic_0.angle,
            **({"cepstrum": cepstrum_info} if cepstrum_info else {}),
            **summarize_eq_changes(final_bp),
        },
    )
