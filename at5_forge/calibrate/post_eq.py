"""Post-cab surgical EQ trial builder supporting real AmpliTube 5 EQ parameter families."""

from __future__ import annotations

from typing import Any

import numpy as np

from at5_forge.calibrate.common import (
    HistoryTracker,
    clone_blueprint,
    compute_calibration_loss,
    get_param_bounds,
    get_slot_list,
)
from at5_forge.dsp.evaluator import evaluate_preset_via_daemon
from at5_forge.dsp.profile_ref import ReferenceProfile
from at5_forge.inventory.models import InventoryDocument
from at5_forge.ir.blueprint import PresetBlueprint, SlotSpec
from at5_forge.ir.targets import TargetsSpec
from at5_forge.vst3.daemon import DaemonClient


def _build_eq_trials(eq_slot: SlotSpec, avail_keys: set[str], inventory: InventoryDocument) -> list[dict[str, float]]:
    """Build bounded parameter trials tailored to the EQ model's real parameter schema."""
    raw_trials: list[dict[str, float]] = []
    if {"HPF", "LPF", "HighGain", "MidGain"} & avail_keys:
        if "HPF" in avail_keys:
            raw_trials.extend([{"HPF": 80.0}, {"HPF": 100.0}])
        if "LPF" in avail_keys:
            raw_trials.extend([{"LPF": 8500.0}, {"LPF": 7000.0}])
        if "HighGain" in avail_keys:
            raw_trials.extend([{"HighGain": -2.0}, {"HighGain": 2.0}])
        if "MidGain" in avail_keys:
            raw_trials.extend([{"MidGain": -2.0}, {"MidGain": 2.0}])
    elif {"HPFreq", "LPFreq", "Low", "Hi"} <= avail_keys:
        # eq-81 (Neve 1081 style)
        raw_trials.extend([{"HPFreq": 80.0}, {"HPFreq": 110.0}, {"LPFreq": 8200.0}, {"Low": -2.0}, {"Hi": 2.0}, {"Hi": -2.0}])
        if "LowPresence" in avail_keys:
            raw_trials.extend([{"LowPresence": -2.0}, {"HiPresence": 2.0}])
    elif {"Freq1", "Gain1", "Freq2", "Gain2"} <= avail_keys:
        # parametric-eq (2-band parametric)
        raw_trials.extend([{"Gain1": -2.5}, {"Gain1": 2.5}, {"Gain2": -2.5}, {"Gain2": 2.5}])
    elif {"Band100", "Band200", "Band400", "Band3200"} <= avail_keys:
        # 6-band-eq / 7-band-graphic-stomp
        raw_trials.extend([{"Band100": -2.5}, {"Band200": -2.5}, {"Band400": -2.0}, {"Band3200": 2.0}, {"Band3200": -2.0}])
        if "Band6400" in avail_keys:
            raw_trials.extend([{"Band6400": 2.0}, {"Band6400": -2.0}])
    elif {"Gain125Hz", "Gain250Hz", "Gain2kHz", "Gain4kHz", "Gain8kHz"} <= avail_keys:
        # eq-pg (10-band graphic)
        raw_trials.extend([{"Gain125Hz": -2.0}, {"Gain250Hz": -2.5}, {"Gain2kHz": 2.0}, {"Gain4kHz": -2.0}, {"Gain8kHz": 2.0}])
    elif {"LFAtten", "HFAtten", "HFBoost"} <= avail_keys:
        # vintage-eq1-a (Pultec style)
        raw_trials.extend([{"LFAtten": 2.0}, {"HFAtten": 2.0}, {"HFBoost": 2.5}])

    bounded: list[dict[str, float]] = []
    for trial in raw_trials:
        upd: dict[str, float] = {}
        for key, val in trial.items():
            if key not in avail_keys:
                continue
            lo, hi = get_param_bounds(inventory, eq_slot.model, key, (-12.0, 12.0) if "Gain" in key or "Band" in key else (0.0, 20000.0))
            if key in eq_slot.params or inventory.items.get(eq_slot.model) is not None:
                # Only clamp strictly when inventory provides real numeric bounds
                item = inventory.items.get(eq_slot.model)
                if item and key in item.params and item.params[key].min_val is not None and item.params[key].max_val is not None:
                    upd[key] = round(max(lo, min(hi, float(val))), 3)
                else:
                    upd[key] = round(float(val), 3)
        if upd:
            bounded.append(upd)
    return bounded


def run_post_eq_trials(
    best_cand: PresetBlueprint,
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
) -> tuple[PresetBlueprint, int]:
    """Run bounded surgical post-cab EQ trials when knob_bindings.post_eq_target_slot is set."""
    guide = ref_profile is not None and ref_lsd_weight > 0.0
    kb = best_cand.knob_bindings
    if kb.post_eq_target_slot is None:
        return best_cand, 0
    slots = get_slot_list(best_cand, kb.post_eq_container)
    if not (0 <= kb.post_eq_target_slot < len(slots)):
        return best_cand, 0

    eq_slot = slots[kb.post_eq_target_slot]
    item = inventory.items.get(eq_slot.model)
    avail_keys = set(eq_slot.params.keys()) | (set(item.params.keys()) if item else set())
    trials = _build_eq_trials(eq_slot, avail_keys, inventory)
    evals = 0
    for upd in trials:
        cand = clone_blueprint(best_cand)
        target_s = get_slot_list(cand, kb.post_eq_container)[kb.post_eq_target_slot]
        target_s.bypass = False
        target_s.params.update(upd)
        rep, _ = evaluate_preset_via_daemon(
            cand,
            targets,
            inventory,
            client,
            di_audio=di_audio,
            di_sr=di_sr,
            di_segments=di_segments,
            include_tech_probes=False,
            dry_bypass_wet=True,
            allow_unlicensed=allow_unlicensed,
            ref_profile=ref_profile,
            guide_by_ref=guide,
        )
        evals += 1
        c_loss = compute_calibration_loss(rep.metrics, targets, ref_lsd_weight=ref_lsd_weight)
        if tracker.record_candidate("stage_2_post_eq", cand, c_loss, rep.hard_failures):
            best_cand = cand
    return best_cand, evals


def summarize_eq_changes(bp: PresetBlueprint) -> dict[str, Any]:
    """Return active post-EQ parameter snapshot for StageResult telemetry."""
    kb = bp.knob_bindings
    if kb.post_eq_target_slot is None:
        return {}
    slots = get_slot_list(bp, kb.post_eq_container)
    if not (0 <= kb.post_eq_target_slot < len(slots)):
        return {}
    slot = slots[kb.post_eq_target_slot]
    return {"post_eq_model": slot.model, "post_eq_bypass": slot.bypass}
