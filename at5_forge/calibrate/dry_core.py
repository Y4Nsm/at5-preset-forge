"""Dry-Core Stage 1 calibration: Stage 1A Gain, Stage 1B Dual-Boundary Gate, Stage 1C Ridge Tone-Stack."""

from __future__ import annotations

from typing import Any

import numpy as np

from at5_forge.calibrate.common import (
    HistoryTracker,
    StageResult,
    clone_blueprint,
    compute_calibration_loss,
    get_param_bounds,
    get_slot_list,
    is_better_candidate,
    make_stage1a_blueprint,
)
from at5_forge.compiler.compile_at5p import compile_blueprint_to_xml
from at5_forge.dsp.di_loader import align_rendered_audio
from at5_forge.dsp.evaluator import bypass_wet_slots, evaluate_preset_via_daemon, extract_segment
from at5_forge.dsp.metrics import compute_8_band_parseval
from at5_forge.dsp.profile_ref import ReferenceProfile
from at5_forge.inventory.models import InventoryDocument
from at5_forge.ir.blueprint import PresetBlueprint
from at5_forge.ir.targets import TargetsSpec
from at5_forge.vst3.daemon import DaemonClient

_BAND_ORDER: tuple[str, ...] = (
    "sub_rumble",
    "thump_fundamental",
    "low_mid_mud",
    "body_honk",
    "mid_bark",
    "presence_bite",
    "fizz_zone",
)


def _soft_hit_rms_db(audio: np.ndarray, sr: int, dyn_seg: tuple[float, float]) -> float:
    seg = extract_segment(audio, sr, dyn_seg)
    mono = np.mean(seg, axis=0) if seg.ndim == 2 else seg
    half = mono[: len(mono) // 2]
    if len(half) < 16:
        return -90.0
    pk = int(np.argmax(np.abs(half)))
    win = half[pk : min(len(half), pk + int(0.45 * sr))]
    return float(20.0 * np.log10(max(float(np.sqrt(np.mean(win ** 2))), 1e-12)))


def run_stage_1a_gain(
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
    """Stage 1A: Tune amp gain and optional pre-OD drive with gate off and single dry mic."""
    kb = bp.knob_bindings
    if kb.amp_gain_param is None:
        return bp, StageResult(stage="stage_1a_gain", skipped=True, loss_before=tracker.best_loss, loss_after=tracker.best_loss, detail="amp_gain_param not bound")

    loss_before = tracker.best_loss
    gain_key = kb.amp_gain_param
    lo, hi = get_param_bounds(inventory, bp.rig.amp.model, gain_key, (0.0, 10.0))
    cur_gain = float(bp.rig.amp.params.get(gain_key, 0.5 * (lo + hi)))
    span = hi - lo
    gain_grid = sorted({round(max(lo, min(hi, cur_gain + delta * span)), 3) for delta in (-0.30, -0.15, 0.0, 0.15, 0.30)})
    guide = ref_profile is not None and ref_lsd_weight > 0.0

    best_s1a_hf = 10 ** 9
    best_s1a_loss = float("inf")
    best_gain = cur_gain
    evals = 0
    for gval in gain_grid:
        cand = make_stage1a_blueprint(bp)
        cand.rig.amp.params[gain_key] = gval
        rep, _ = evaluate_preset_via_daemon(
            cand, targets, inventory, client,
            di_audio=di_audio, di_sr=di_sr, di_segments=di_segments,
            include_tech_probes=False, dry_bypass_wet=True, allow_unlicensed=allow_unlicensed,
            ref_profile=ref_profile, guide_by_ref=guide,
        )
        evals += 1
        cand_loss = compute_calibration_loss(rep.metrics, targets, ref_lsd_weight=ref_lsd_weight)
        if is_better_candidate(rep.hard_failures, cand_loss, best_s1a_hf, best_s1a_loss):
            best_s1a_hf, best_s1a_loss, best_gain = rep.hard_failures, cand_loss, gval

    best_pre: float | None = None
    if kb.pre_drive_slot_index is not None and kb.pre_drive_param is not None:
        stomp_slots = bp.rig.stomp_pre
        if 0 <= kb.pre_drive_slot_index < len(stomp_slots):
            slot = stomp_slots[kb.pre_drive_slot_index]
            plo, phi = get_param_bounds(inventory, slot.model, kb.pre_drive_param, (0.0, 10.0))
            cur_pre = float(slot.params.get(kb.pre_drive_param, 0.5 * (plo + phi)))
            pspan = phi - plo
            pre_grid = sorted({round(max(plo, min(phi, cur_pre + d * pspan)), 3) for d in (-0.2, 0.0, 0.2)})
            best_pre = cur_pre
            for pval in pre_grid:
                cand = make_stage1a_blueprint(bp)
                cand.rig.amp.params[gain_key] = best_gain
                cand.rig.stomp_pre[kb.pre_drive_slot_index].params[kb.pre_drive_param] = pval
                rep, _ = evaluate_preset_via_daemon(
                    cand, targets, inventory, client,
                    di_audio=di_audio, di_sr=di_sr, di_segments=di_segments,
                    include_tech_probes=False, dry_bypass_wet=True, allow_unlicensed=allow_unlicensed,
                    ref_profile=ref_profile, guide_by_ref=guide,
                )
                evals += 1
                cand_loss = compute_calibration_loss(rep.metrics, targets, ref_lsd_weight=ref_lsd_weight)
                if is_better_candidate(rep.hard_failures, cand_loss, best_s1a_hf, best_s1a_loss):
                    best_s1a_hf, best_s1a_loss, best_pre = rep.hard_failures, cand_loss, pval

    candidate = clone_blueprint(bp)
    candidate.rig.amp.params[gain_key] = best_gain
    if best_pre is not None and kb.pre_drive_slot_index is not None and kb.pre_drive_param is not None:
        candidate.rig.stomp_pre[kb.pre_drive_slot_index].params[kb.pre_drive_param] = best_pre

    rep_full, _ = evaluate_preset_via_daemon(
        candidate, targets, inventory, client,
        di_audio=di_audio, di_sr=di_sr, di_segments=di_segments,
        include_tech_probes=False, dry_bypass_wet=True, allow_unlicensed=allow_unlicensed,
        ref_profile=ref_profile, guide_by_ref=guide,
    )
    evals += 1
    loss_after = compute_calibration_loss(rep_full.metrics, targets, ref_lsd_weight=ref_lsd_weight)
    accepted = tracker.record_candidate("stage_1a", candidate, loss_after, rep_full.hard_failures)
    if accepted:
        return candidate, StageResult(
            stage="stage_1a_gain",
            improved=True,
            loss_before=loss_before,
            loss_after=loss_after,
            evaluations=evals,
            changes={gain_key: best_gain, **({kb.pre_drive_param: best_pre} if best_pre is not None and kb.pre_drive_param else {})},
        )
    rolled = tracker.rollback_to_best()
    return rolled, StageResult(
        stage="stage_1a_gain",
        improved=False,
        rolled_back=True,
        loss_before=loss_before,
        loss_after=tracker.best_loss,
        evaluations=evals,
        detail="No strict gain improvement over baseline; kept best.yaml.",
    )


def run_stage_1b_gate_bisection(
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
) -> tuple[PresetBlueprint, StageResult]:
    """Stage 1B: 5-step dual-boundary bisection on noise gate threshold."""
    kb = bp.knob_bindings
    if kb.gate_slot_index is None or kb.gate_threshold_param is None:
        return bp, StageResult(stage="stage_1b_gate", skipped=True, loss_before=tracker.best_loss, loss_after=tracker.best_loss, detail="No gate slot bound")
    if "dynamic_touch" not in di_segments or "silence_pre" not in di_segments:
        return bp, StageResult(stage="stage_1b_gate", skipped=True, loss_before=tracker.best_loss, loss_after=tracker.best_loss, detail="Segmented silence_pre/dynamic_touch not present on continuous DI")
    slots = get_slot_list(bp, kb.gate_container)
    if not (0 <= kb.gate_slot_index < len(slots)):
        return bp, StageResult(stage="stage_1b_gate", skipped=True, loss_before=tracker.best_loss, loss_after=tracker.best_loss, detail="gate_slot_index out of range")

    loss_before = tracker.best_loss
    gate_slug = slots[kb.gate_slot_index].model
    th_key = kb.gate_threshold_param
    lo, hi = get_param_bounds(inventory, gate_slug, th_key, (-90.0, -10.0))

    # Measure gate-bypassed baseline soft-hit RMS on dynamic_touch
    bp_off = clone_blueprint(bp)
    get_slot_list(bp_off, kb.gate_container)[kb.gate_slot_index].bypass = True
    _, aud_off = evaluate_preset_via_daemon(
        bp_off, targets, inventory, client,
        di_audio=di_audio, di_sr=di_sr, di_segments=di_segments,
        include_tech_probes=False, dry_bypass_wet=True, allow_unlicensed=allow_unlicensed,
    )
    soft_base_db = _soft_hit_rms_db(aud_off, di_sr, di_segments["dynamic_touch"])

    def eval_th(th: float) -> tuple[bool, float, PresetBlueprint, int]:
        gate_idx = kb.gate_slot_index
        assert gate_idx is not None
        cand = clone_blueprint(bp)
        gslot = get_slot_list(cand, kb.gate_container)[gate_idx]
        gslot.bypass = False
        gslot.params[th_key] = round(th, 3)
        rep, aud = evaluate_preset_via_daemon(
            cand, targets, inventory, client,
            di_audio=di_audio, di_sr=di_sr, di_segments=di_segments,
            include_tech_probes=False, dry_bypass_wet=True, allow_unlicensed=allow_unlicensed,
        )
        m = rep.metrics
        soft_loss = soft_base_db - _soft_hit_rms_db(aud, di_sr, di_segments["dynamic_touch"])
        feasible = (
            float(m["silence_floor_dbfs"]) <= targets.dry_core.silence_floor_max_dbfs
            and float(m["lead_max_20ms_drop_db"]) <= 12.0
            and not bool(m["gate_cliff_detected"])
            and soft_loss < 1.5
        )
        return feasible, compute_calibration_loss(m, targets), cand, rep.hard_failures

    evals = 1
    # Determine open vs closed polarity automatically
    cand_lo = clone_blueprint(bp)
    get_slot_list(cand_lo, kb.gate_container)[kb.gate_slot_index].bypass = False
    get_slot_list(cand_lo, kb.gate_container)[kb.gate_slot_index].params[th_key] = lo
    rep_lo, _ = evaluate_preset_via_daemon(cand_lo, targets, inventory, client, di_audio=di_audio, di_sr=di_sr, di_segments=di_segments, include_tech_probes=False, dry_bypass_wet=True, allow_unlicensed=allow_unlicensed)
    cand_hi = clone_blueprint(bp)
    get_slot_list(cand_hi, kb.gate_container)[kb.gate_slot_index].bypass = False
    get_slot_list(cand_hi, kb.gate_container)[kb.gate_slot_index].params[th_key] = hi
    rep_hi, _ = evaluate_preset_via_daemon(cand_hi, targets, inventory, client, di_audio=di_audio, di_sr=di_sr, di_segments=di_segments, include_tech_probes=False, dry_bypass_wet=True, allow_unlicensed=allow_unlicensed)
    evals += 2

    open_val, closed_val = (lo, hi) if float(rep_lo.metrics["silence_floor_dbfs"]) >= float(rep_hi.metrics["silence_floor_dbfs"]) else (hi, lo)

    best_cand: PresetBlueprint | None = None
    best_loss = float("inf")
    best_hf = 10 ** 9
    for _ in range(5):
        mid = 0.5 * (open_val + closed_val)
        feasible, c_loss, cand, c_hf = eval_th(mid)
        evals += 1
        if feasible:
            if c_loss < best_loss:
                best_loss, best_cand, best_hf = c_loss, cand, c_hf
            closed_val = mid  # try gentler gate toward open_val
        else:
            open_val = mid  # move toward closed_val

    if best_cand is not None and tracker.record_candidate("stage_1b", best_cand, best_loss, best_hf):
        val = get_slot_list(best_cand, kb.gate_container)[kb.gate_slot_index].params[th_key]
        return best_cand, StageResult(stage="stage_1b_gate", improved=True, loss_before=loss_before, loss_after=best_loss, evaluations=evals, changes={th_key: val})

    return tracker.rollback_to_best(), StageResult(stage="stage_1b_gate", improved=False, rolled_back=True, loss_before=loss_before, loss_after=tracker.best_loss, evaluations=evals, detail="Kept best.yaml after gate bisection.")


def run_stage_1c_tone_stack_jacobian(
    bp: PresetBlueprint,
    targets: TargetsSpec,
    inventory: InventoryDocument,
    client: DaemonClient,
    di_audio: np.ndarray,
    di_sr: int,
    di_segments: dict[str, tuple[float, float]],
    tracker: HistoryTracker,
    *,
    max_iters: int = 2,
    allow_unlicensed: bool = False,
    ref_profile: ReferenceProfile | None = None,
    ref_lsd_weight: float = 0.0,
) -> tuple[PresetBlueprint, StageResult]:
    """Stage 1C: Coupled tone-stack Ridge Jacobian over short 1.5 s power-chord clip."""
    guide = ref_profile is not None and ref_lsd_weight > 0.0
    kb = bp.knob_bindings
    knob_keys = [
        k
        for k in (kb.amp_bass_param, kb.amp_mid_param, kb.amp_treble_param, kb.amp_presence_param, *kb.amp_geq_params)
        if k is not None
    ]
    if not knob_keys:
        return bp, StageResult(stage="stage_1c_tone_stack", skipped=True, loss_before=tracker.best_loss, loss_after=tracker.best_loss, detail="No amp tone-stack knobs bound")

    loss_before = tracker.best_loss
    hf_before = tracker.best_hard_failures
    pc_seg = di_segments.get("power_chord_sustain") or next(iter(di_segments.values()))
    clip_end = min(pc_seg[1], pc_seg[0] + 1.5)
    clip = extract_segment(di_audio, di_sr, (pc_seg[0], clip_end))
    reported_lat = int(client.health().get("reported_latency_samples", 7))

    def measure_bands(cand: PresetBlueprint) -> np.ndarray:
        dry_cand = bypass_wet_slots(cand)
        xml_txt = compile_blueprint_to_xml(dry_cand, inventory, allow_unlicensed=allow_unlicensed)
        wet, _ = client.render_array(xml_txt, clip, di_sr, preset_name=dry_cand.meta.name)
        aligned, _ = align_rendered_audio(clip, wet, di_sr, reported_latency_samples=reported_lat)
        bdict = compute_8_band_parseval(aligned, di_sr, tuning_root_hz=targets.tuning_root_hz)
        return np.array([float(bdict[b]) for b in _BAND_ORDER], dtype=np.float64)

    target_mid = np.array([0.5 * (getattr(targets.spectral, b).min_db + getattr(targets.spectral, b).max_db) for b in _BAND_ORDER], dtype=np.float64)
    bounds = [get_param_bounds(inventory, bp.rig.amp.model, k, (0.0, 10.0)) for k in knob_keys]

    cur = clone_blueprint(bp)
    evals = 0
    for _ in range(max_iters):
        y0 = measure_bands(cur)
        evals += 1
        err = target_mid - y0
        jac = np.zeros((len(_BAND_ORDER), len(knob_keys)), dtype=np.float64)
        for j, (key, (lo, hi)) in enumerate(zip(knob_keys, bounds, strict=True)):
            base_v = float(cur.rig.amp.params.get(key, 0.5 * (lo + hi)))
            step = 1.5 if base_v + 1.5 <= hi else -1.5
            pert = clone_blueprint(cur)
            pert.rig.amp.params[key] = round(max(lo, min(hi, base_v + step)), 3)
            y_p = measure_bands(pert)
            evals += 1
            jac[:, j] = (y_p - y0) / step

        w_diag = np.diag([2.5 if (y0[i] < getattr(targets.spectral, _BAND_ORDER[i]).min_db or y0[i] > getattr(targets.spectral, _BAND_ORDER[i]).max_db) else 0.5 for i in range(len(_BAND_ORDER))])
        lhs = jac.T @ w_diag @ jac + 0.5 * np.eye(len(knob_keys))
        rhs = jac.T @ w_diag @ err
        delta = np.clip(np.linalg.solve(lhs, rhs), -2.0, 2.0)

        for alpha in (1.0, 0.5):
            cand = clone_blueprint(cur)
            for key, (lo, hi), d in zip(knob_keys, bounds, delta, strict=True):
                v0 = float(cur.rig.amp.params.get(key, 0.5 * (lo + hi)))
                cand.rig.amp.params[key] = round(max(lo, min(hi, v0 + alpha * float(d))), 3)
            rep, _ = evaluate_preset_via_daemon(
                cand, targets, inventory, client,
                di_audio=di_audio, di_sr=di_sr, di_segments=di_segments,
                include_tech_probes=False, dry_bypass_wet=True, allow_unlicensed=allow_unlicensed,
                ref_profile=ref_profile, guide_by_ref=guide,
            )
            evals += 1
            c_loss = compute_calibration_loss(rep.metrics, targets, ref_lsd_weight=ref_lsd_weight)
            if tracker.record_candidate("stage_1c", cand, c_loss, rep.hard_failures):
                cur = cand
                break

    if is_better_candidate(tracker.best_hard_failures, tracker.best_loss, hf_before, loss_before):
        changes: dict[str, Any] = {k: cur.rig.amp.params.get(k) for k in knob_keys}
        return cur, StageResult(stage="stage_1c_tone_stack", improved=True, loss_before=loss_before, loss_after=tracker.best_loss, evaluations=evals, changes=changes)
    return tracker.rollback_to_best(), StageResult(stage="stage_1c_tone_stack", improved=False, rolled_back=True, loss_before=loss_before, loss_after=tracker.best_loss, evaluations=evals, detail="Rolled back tone-stack to best.yaml.")
