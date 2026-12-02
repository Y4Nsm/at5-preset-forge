"""Shared calibration loss function, blueprint mutators, bounds helpers, and best.yaml tracker."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from at5_forge.dsp.evaluator import bypass_wet_slots
from at5_forge.inventory.models import InventoryDocument
from at5_forge.ir.blueprint import PresetBlueprint, SlotSpec, load_blueprint_yaml
from at5_forge.ir.targets import TargetsSpec

_MUSICAL_BANDS: tuple[str, ...] = (
    "sub_rumble",
    "thump_fundamental",
    "low_mid_mud",
    "body_honk",
    "mid_bark",
    "presence_bite",
    "fizz_zone",
)


class StageResult(BaseModel):
    """Structured telemetry record for a single calibrator stage."""

    model_config = ConfigDict(extra="forbid")

    stage: str
    skipped: bool = False
    improved: bool = False
    rolled_back: bool = False
    loss_before: float
    loss_after: float
    evaluations: int = 0
    changes: dict[str, Any] = Field(default_factory=dict)
    detail: str = ""


def clone_blueprint(bp: PresetBlueprint) -> PresetBlueprint:
    """Return an independent deep copy of a PresetBlueprint."""
    return PresetBlueprint.model_validate(bp.model_dump())


def get_slot_list(bp: PresetBlueprint, container_name: str) -> list[SlotSpec]:
    """Return mutable slot list reference matching a KnobBindings container key."""
    mapping: dict[str, list[SlotSpec]] = {
        "stomp_pre": bp.rig.stomp_pre,
        "stomp_pre_2": bp.rig.stomp_pre_2,
        "loop_fx": bp.rig.loop_fx,
        "rack_post": bp.rig.rack_post,
        "rack_master": bp.rig.rack_master,
    }
    if container_name not in mapping:
        raise ValueError(f"Unknown container: {container_name}")
    return mapping[container_name]


def make_dry_core_blueprint(bp: PresetBlueprint) -> PresetBlueprint:
    """Bypass all is_wet_fx slots for deterministic Dry-Core optimization."""
    return bypass_wet_slots(bp)


def make_stage1a_blueprint(bp: PresetBlueprint) -> PresetBlueprint:
    """Prepare isolated Dry-Core Stage 1A blueprint: wet bypassed, gate bypassed, single dry mic."""
    dry = bypass_wet_slots(bp)
    kb = dry.knob_bindings
    if kb.gate_slot_index is not None:
        slots = get_slot_list(dry, kb.gate_container)
        if 0 <= kb.gate_slot_index < len(slots):
            slots[kb.gate_slot_index].bypass = True
    if dry.rig.cab.mic_1 is not None:
        dry.rig.cab.mic_1.mute = True
    if dry.rig.cab.room is not None:
        dry.rig.cab.room.mute = True
    return dry


def restore_original_wet_flags(dry_bp: PresetBlueprint, original_bp: PresetBlueprint) -> PresetBlueprint:
    """Re-apply original is_wet_fx bypass states from original_bp onto calibrated dry_bp."""
    out = clone_blueprint(dry_bp)
    for cname in ("stomp_pre", "stomp_pre_2", "loop_fx", "rack_post", "rack_master"):
        dst_slots = get_slot_list(out, cname)
        src_slots = get_slot_list(original_bp, cname)
        for idx, slot in enumerate(dst_slots):
            if slot.is_wet_fx and idx < len(src_slots):
                slot.bypass = src_slots[idx].bypass
    return out


def get_param_bounds(
    inventory: InventoryDocument,
    slug: str,
    param_key: str,
    default: tuple[float, float] = (0.0, 10.0),
) -> tuple[float, float]:
    """Read parameter [min, max] bounds from inventory.json with safe fallback for sparse corpus obs."""
    item = inventory.items.get(slug)
    if item is None:
        return default
    pspec = item.params.get(param_key)
    if pspec is None:
        return default
    lo = float(pspec.min_val) if pspec.min_val is not None else default[0]
    hi = float(pspec.max_val) if pspec.max_val is not None else default[1]
    if lo >= hi:
        return default
    if pspec.value_type == "bool" or (0.0 <= lo and hi <= 1.0):
        return (lo, hi)
    if 0.0 <= lo and 1.0 < hi <= 10.0 and (hi - lo) < 5.0 and len(pspec.observed_values) <= 8:
        new_lo = 1.0 if abs(lo - 1.0) < 1e-6 else default[0]
        return (new_lo, max(hi, default[1]))
    return (lo, hi)


def compute_calibration_loss(
    metrics: dict[str, Any],
    targets: TargetsSpec,
    *,
    ref_lsd_weight: float = 0.0,
) -> float:
    """Compute scalar objective combining hard-gate penalties and 8-band/CR_eff proximity."""
    loss = 0.0
    bands: dict[str, float] = metrics.get("bands_db", {})
    for name in _MUSICAL_BANDS:
        if name not in bands:
            continue
        val = float(bands[name])
        br = getattr(targets.spectral, name)
        if val < br.min_db:
            d = br.min_db - val
            loss += 3.0 * (d ** 2) + 2.0 * d
        elif val > br.max_db:
            d = val - br.max_db
            loss += 3.0 * (d ** 2) + 2.0 * d
        else:
            mid = 0.5 * (br.min_db + br.max_db)
            half = max(0.5 * (br.max_db - br.min_db), 1.0)
            loss += 0.08 * (((val - mid) / half) ** 2)

    ultra = float(bands.get("ultrasonic_air", -90.0))
    if ultra > targets.spectral.ultrasonic_air.max_db:
        loss += 120.0 * (ultra - targets.spectral.ultrasonic_air.max_db)

    dc = float(metrics.get("dc_offset_dbfs", -90.0))
    if dc > -45.0:
        loss += 120.0 * (dc + 45.0)

    ftb = float(metrics.get("fizz_to_bite_db", -20.0))
    if ftb > targets.dry_core.fizz_to_bite_max_db:
        loss += 120.0 * (ftb - targets.dry_core.fizz_to_bite_max_db)

    fr = float(metrics.get("flub_ratio", 1.0))
    if fr > targets.dry_core.flub_ratio_max:
        loss += 250.0 * (fr - targets.dry_core.flub_ratio_max)

    if bool(metrics.get("gate_cliff_detected", False)):
        loss += 200.0

    r2 = float(metrics.get("schroeder_r2", 1.0))
    if r2 < targets.dry_core.schroeder_r2_min:
        loss += 250.0 * (targets.dry_core.schroeder_r2_min - r2)

    lead_cut = float(metrics.get("lead_max_20ms_drop_db", 0.0))
    if lead_cut > 12.0:
        loss += 80.0 * (lead_cut - 12.0)

    whistle = float(metrics.get("whistle_prominence_db", 0.0))
    if whistle > targets.dry_core.whistle_prominence_max_db:
        loss += 4.0 * (whistle - targets.dry_core.whistle_prominence_max_db)

    sil = float(metrics.get("silence_floor_dbfs", -80.0))
    if sil > targets.dry_core.silence_floor_max_dbfs:
        loss += 1.5 * (sil - targets.dry_core.silence_floor_max_dbfs)

    cr = float(metrics.get("cr_eff", 2.5))
    if cr < targets.dry_core.cr_eff_min:
        loss += 6.0 * (targets.dry_core.cr_eff_min - cr)
    elif cr > targets.dry_core.cr_eff_max:
        loss += 6.0 * (cr - targets.dry_core.cr_eff_max)

    tp = float(metrics.get("true_peak_dbtp", -6.0))
    if tp > targets.wet_rig.true_peak_max_dbtp:
        loss += 120.0 * (tp - targets.wet_rig.true_peak_max_dbtp)

    mc = float(metrics.get("mono_correlation", 1.0))
    if mc < targets.wet_rig.mono_correlation_min:
        loss += 250.0 * (targets.wet_rig.mono_correlation_min - mc)

    if ref_lsd_weight > 0.0 and "ref_masked_lsd_db" in metrics:
        loss += ref_lsd_weight * min(float(metrics["ref_masked_lsd_db"]), 12.0)

    return round(float(loss), 5)


def is_better_candidate(new_hf: int, new_loss: float, best_hf: int, best_loss: float) -> bool:
    """Lexicographic improvement check: fewer hard failures first, then strictly lower loss."""
    return (new_hf < best_hf) or (new_hf == best_hf and new_loss < best_loss - 1e-6)


class HistoryTracker:
    """Persists calibration iterations and manages atomic .forge-history/best.yaml rollback."""

    def __init__(self, history_dir: Path, *, reset_history: bool = True) -> None:
        self.history_dir = history_dir
        self.history_dir.mkdir(parents=True, exist_ok=True)
        self.reset_history = reset_history
        if reset_history:
            for stale in self.history_dir.glob("iter_*.yaml"):
                stale.unlink(missing_ok=True)
        self.best_yaml_path = history_dir / "best.yaml"
        self.best_loss: float = float("inf")
        self.best_hard_failures: int = 10 ** 9
        self.records: list[dict[str, Any]] = []

    def record_candidate(
        self,
        stage: str,
        bp: PresetBlueprint,
        loss: float,
        hard_failures: int,
    ) -> bool:
        """Persist candidate YAML and promote to best.yaml iff strictly better (when reset_history=True)."""
        idx = len(self.records)
        yaml_text = yaml.safe_dump(bp.model_dump(), sort_keys=False, allow_unicode=True)
        is_better = is_better_candidate(hard_failures, loss, self.best_hard_failures, self.best_loss)

        if self.reset_history:
            iter_path = self.history_dir / f"iter_{idx:03d}_{stage}.yaml"
            iter_path.write_text(yaml_text, encoding="utf-8", newline="\n")
            if is_better or not self.best_yaml_path.exists():
                self.best_loss = loss
                self.best_hard_failures = hard_failures
                self.best_yaml_path.write_text(yaml_text, encoding="utf-8", newline="\n")
                accepted = True
            else:
                accepted = False
        else:
            accepted = is_better
            if accepted:
                self.best_loss = loss
                self.best_hard_failures = hard_failures

        self.records.append(
            {
                "iter": idx,
                "stage": stage,
                "loss": round(loss, 5),
                "hard_failures": hard_failures,
                "accepted_as_best": accepted,
            }
        )
        hist_name = "history.json" if self.reset_history else "audit_history.json"
        (self.history_dir / hist_name).write_text(json.dumps(self.records, indent=2) + "\n", encoding="utf-8")
        return accepted

    def rollback_to_best(self) -> PresetBlueprint:
        """Reload best accepted PresetBlueprint directly from .forge-history/best.yaml."""
        if not self.best_yaml_path.is_file():
            raise FileNotFoundError(f"Missing best.yaml at {self.best_yaml_path}")
        return load_blueprint_yaml(self.best_yaml_path)
