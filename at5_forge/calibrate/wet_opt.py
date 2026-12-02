"""Bounded Stage 3 coordinate search over Wet-FX (reverb & modulation) using DRR and wet features."""

from __future__ import annotations

from typing import Any

import numpy as np

from at5_forge.calibrate.common import (
    clone_blueprint,
    compute_calibration_loss,
    get_param_bounds,
    get_slot_list,
    is_better_candidate,
)
from at5_forge.dsp.evaluator import compute_drr_db, evaluate_preset_via_daemon
from at5_forge.dsp.profile_ref import ReferenceProfile
from at5_forge.dsp.reports import DSPReport
from at5_forge.dsp.wet_features import extract_wet_features
from at5_forge.inventory.models import InventoryDocument
from at5_forge.ir.blueprint import PresetBlueprint, SlotSpec
from at5_forge.ir.targets import TargetsSpec
from at5_forge.vst3.daemon import DaemonClient


def _wet_score(
    report: DSPReport,
    drr_db: float,
    wet_feat: dict[str, Any],
    targets: TargetsSpec,
    ref_profile: ReferenceProfile | None,
    ref_lsd_weight: float,
) -> float:
    base = compute_calibration_loss(report.metrics, targets, ref_lsd_weight=ref_lsd_weight)
    mid_drr = 0.5 * (targets.wet_rig.drr_min_db + targets.wet_rig.drr_max_db)
    drr_pen = 0.25 * abs(drr_db - mid_drr)
    if drr_db < targets.wet_rig.drr_min_db:
        drr_pen += 4.0 * (targets.wet_rig.drr_min_db - drr_db)
    elif drr_db > targets.wet_rig.drr_max_db:
        drr_pen += 4.0 * (drr_db - targets.wet_rig.drr_max_db)

    ref_wet_pen = 0.0
    if ref_profile is not None and ref_profile.wet_features:
        rr = ref_profile.wet_features.get("reverb_tail", {})
        yr = wet_feat.get("reverb_tail", {})
        if float(rr.get("rt60_s", 0.0)) > 0.0:
            ref_wet_pen += 1.5 * abs(float(yr.get("rt60_s", 0.0)) - float(rr["rt60_s"]))
        rl = ref_profile.wet_features.get("lfo", {})
        yl = wet_feat.get("lfo", {})
        if rl.get("lfo_detected"):
            ref_wet_pen += 2.0 * abs(float(yl.get("lfo_rate_hz", 0.0)) - float(rl.get("lfo_rate_hz", 0.0)))
    elif float(report.metrics.get("mono_correlation", 1.0)) < 0.25:
        ref_wet_pen += 5.0 * (0.25 - float(report.metrics["mono_correlation"]))

    return round(base + drr_pen + ref_wet_pen, 5)


def _slot_trials(
    slot: SlotSpec,
    inventory: InventoryDocument,
    keys_and_deltas: tuple[tuple[str, tuple[float, ...]], ...],
) -> list[dict[str, float]]:
    item = inventory.items.get(slot.model)
    avail = set(slot.params.keys()) | (set(item.params.keys()) if item else set())
    trials: list[dict[str, float]] = []
    for key, rel_steps in keys_and_deltas:
        if key not in avail or not isinstance(slot.params.get(key, 0.0), (int, float)):
            continue
        lo, hi = get_param_bounds(inventory, slot.model, key, (0.0, 100.0))
        cur = float(slot.params.get(key, 0.5 * (lo + hi)))
        span = max(hi - lo, 1e-3)
        for rel in rel_steps:
            nxt = round(max(lo, min(hi, cur + rel * span)), 3)
            if abs(nxt - cur) > 1e-4:
                trials.append({key: nxt})
    return trials


def run_stage_3_wet_opt(
    wet_bp: PresetBlueprint,
    best_report: DSPReport,
    best_audio: np.ndarray,
    ref_dry: np.ndarray,
    targets: TargetsSpec,
    inventory: InventoryDocument,
    client: DaemonClient,
    di_audio: np.ndarray,
    di_sr: int,
    di_segments: dict[str, tuple[float, float]],
    *,
    allow_unlicensed: bool = False,
    ref_profile: ReferenceProfile | None = None,
    ref_lsd_weight: float = 0.0,
) -> tuple[PresetBlueprint, DSPReport, np.ndarray, int, dict[str, Any]]:
    """Run <= 8 bounded Wet-FX trials over bound reverb and modulation slots."""
    kb = wet_bp.knob_bindings
    candidates: list[tuple[str, int, dict[str, float]]] = []
    if kb.wet_reverb_slot_index is not None:
        r_slots = get_slot_list(wet_bp, kb.wet_reverb_container)
        if 0 <= kb.wet_reverb_slot_index < len(r_slots) and not r_slots[kb.wet_reverb_slot_index].bypass:
            r_trials = _slot_trials(
                r_slots[kb.wet_reverb_slot_index],
                inventory,
                (("Mix", (-0.15, 0.15)), ("DecayTime", (-0.2, 0.2)), ("Decay", (-0.2, 0.2)), ("Hpf", (0.15,))),
            )
            candidates.extend((kb.wet_reverb_container, kb.wet_reverb_slot_index, u) for u in r_trials[:4])
    if kb.wet_mod_slot_index is not None:
        m_slots = get_slot_list(wet_bp, kb.wet_mod_container)
        if 0 <= kb.wet_mod_slot_index < len(m_slots) and not m_slots[kb.wet_mod_slot_index].bypass:
            m_trials = _slot_trials(
                m_slots[kb.wet_mod_slot_index],
                inventory,
                (("Mix", (-0.15, 0.15)), ("Depth", (-0.2, 0.2)), ("Chorus", (-0.2, 0.2)), ("Rate", (-0.2, 0.2)), ("Speed", (-0.2, 0.2))),
            )
            candidates.extend((kb.wet_mod_container, kb.wet_mod_slot_index, u) for u in m_trials[:4])

    if not candidates:
        return wet_bp, best_report, best_audio, 0, {}

    best_drr = compute_drr_db(ref_dry, best_audio, di_sr, di_segments)
    best_wf = extract_wet_features(best_audio, di_sr)
    best_hf = best_report.hard_failures
    best_sc = _wet_score(best_report, best_drr, best_wf, targets, ref_profile, ref_lsd_weight)
    evals = 0
    changes: dict[str, Any] = {}

    for cname, sidx, upd in candidates[:8]:
        cand = clone_blueprint(wet_bp)
        get_slot_list(cand, cname)[sidx].params.update(upd)
        rep, aud = evaluate_preset_via_daemon(
            cand,
            targets,
            inventory,
            client,
            di_audio=di_audio,
            di_sr=di_sr,
            di_segments=di_segments,
            include_tech_probes=False,
            dry_bypass_wet=False,
            allow_unlicensed=allow_unlicensed,
            ref_profile=ref_profile,
            guide_by_ref=ref_lsd_weight > 0.0,
        )
        evals += 1
        drr_c = compute_drr_db(ref_dry, aud, di_sr, di_segments)
        wf_c = extract_wet_features(aud, di_sr)
        sc_c = _wet_score(rep, drr_c, wf_c, targets, ref_profile, ref_lsd_weight)
        if is_better_candidate(rep.hard_failures, sc_c, best_hf, best_sc):
            wet_bp, best_report, best_audio = cand, rep, aud
            best_hf, best_sc = rep.hard_failures, sc_c
            changes.update(upd)

    return wet_bp, best_report, best_audio, evals, changes
