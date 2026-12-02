"""Helper checks for inventory slug resolution, parameters, and knob bindings."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from at5_forge.inventory.models import GearCategory, GearItem, InventoryDocument, ParamSpec
from at5_forge.inventory.query import suggest_similar
from at5_forge.ir.blueprint import PresetBlueprint, SlotSpec

IssueSeverity = Literal["error", "warning", "info"]


class ValidationIssue(BaseModel):
    """Single actionable diagnostic produced by validate_blueprint."""

    model_config = ConfigDict(extra="forbid")

    severity: IssueSeverity
    code: str
    path: str
    message: str
    did_you_mean: list[str] = Field(default_factory=list)
    hint: str | None = None


def add_issue(
    issues: list[ValidationIssue],
    severity: IssueSeverity,
    code: str,
    path: str,
    message: str,
    *,
    did_you_mean: list[str] | None = None,
    hint: str | None = None,
) -> None:
    issues.append(
        ValidationIssue(
            severity=severity,
            code=code,
            path=path,
            message=message,
            did_you_mean=did_you_mean or [],
            hint=hint,
        )
    )


def find_by_slug_or_name(
    inventory: InventoryDocument,
    identifier: str,
    allowed_categories: tuple[GearCategory, ...],
) -> GearItem | None:
    direct = inventory.items.get(identifier)
    if direct is not None:
        return direct
    low = identifier.strip().lower()
    for item in inventory.items.values():
        if item.category in allowed_categories and item.display_name.lower() == low:
            return item
    return None


def resolve_and_check_item(
    inventory: InventoryDocument,
    identifier: str,
    allowed_categories: tuple[GearCategory, ...],
    path: str,
    issues: list[ValidationIssue],
    *,
    allow_unlicensed: bool,
    guid_override: str | None = None,
) -> GearItem | None:
    if guid_override:
        return None
    item = find_by_slug_or_name(inventory, identifier, allowed_categories)
    if item is None:
        cands = [it.slug for it in inventory.items.values() if it.category in allowed_categories]
        if not cands:
            cands = list(inventory.items.keys())
        suggestions = suggest_similar(identifier, cands, limit=5)
        cat_hint = allowed_categories[0]
        add_issue(
            issues,
            "error",
            "UNKNOWN_GEAR_SLUG",
            path,
            f"Unknown gear slug {identifier!r} (expected category: {', '.join(allowed_categories)}).",
            did_you_mean=suggestions,
            hint=f'at5-forge inventory search --category {cat_hint} --query "{identifier}" --json',
        )
        return None

    if item.category not in allowed_categories:
        add_issue(
            issues,
            "error",
            "CATEGORY_MISMATCH",
            path,
            f"Slug {item.slug!r} has category {item.category!r}, expected {', '.join(allowed_categories)}.",
        )
        return None

    if item.authorized is False and not allow_unlicensed:
        add_issue(
            issues,
            "error",
            "UNLICENSED_GEAR",
            path,
            f"Gear {item.slug!r} ({item.display_name}) is marked authorized=false in inventory.",
            hint="Swap to a licensed CS model or pass --allow-unlicensed for diagnostic inspection.",
        )
    return item


def check_params(
    item: GearItem | None,
    params: dict[str, object],
    path: str,
    issues: list[ValidationIssue],
) -> None:
    if item is None or not item.params:
        return
    alias_map = {k: spec.has_typo_alias for k, spec in item.params.items() if spec.has_typo_alias}
    for pname, pval in params.items():
        spec: ParamSpec | None = item.params.get(pname)
        if spec is None:
            suggestions = suggest_similar(pname, item.params.keys(), alias_map=alias_map, limit=5)
            add_issue(
                issues,
                "error",
                "UNKNOWN_PARAM",
                f"{path}.params.{pname}",
                f"Unknown parameter {pname!r} on {item.slug!r}.",
                did_you_mean=suggestions,
                hint=f"at5-forge inventory inspect {item.slug} --json",
            )
            continue
        if isinstance(pval, (int, float)) and not isinstance(pval, bool):
            if spec.min_val is not None and spec.max_val is not None:
                if float(pval) < spec.min_val or float(pval) > spec.max_val:
                    add_issue(
                        issues,
                        "warning",
                        "PARAM_OUT_OF_OBSERVED_RANGE",
                        f"{path}.params.{pname}",
                        f"Value {pval} for {pname!r} is outside observed range [{spec.min_val}, {spec.max_val}].",
                    )


def check_slot_list(
    inventory: InventoryDocument,
    slots: Iterable[SlotSpec],
    allowed_categories: tuple[GearCategory, ...],
    base_path: str,
    issues: list[ValidationIssue],
    *,
    allow_unlicensed: bool,
) -> list[GearItem | None]:
    resolved: list[GearItem | None] = []
    for idx, slot in enumerate(slots):
        spath = f"{base_path}[{idx}]"
        item = resolve_and_check_item(
            inventory,
            slot.model,
            allowed_categories,
            f"{spath}.model",
            issues,
            allow_unlicensed=allow_unlicensed,
            guid_override=slot.guid_override,
        )
        check_params(item, dict(slot.params), spath, issues)
        resolved.append(item)
    return resolved


def check_knob_bindings(
    bp: PresetBlueprint,
    amp_item: GearItem | None,
    slot_map: dict[str, list[GearItem | None]],
    issues: list[ValidationIssue],
) -> None:
    kb = bp.knob_bindings
    for field_name in (
        "amp_gain_param",
        "amp_bass_param",
        "amp_mid_param",
        "amp_treble_param",
        "amp_presence_param",
        "amp_master_param",
    ):
        param_name = getattr(kb, field_name)
        if param_name and amp_item is not None and amp_item.params and param_name not in amp_item.params:
            add_issue(
                issues,
                "error",
                "INVALID_KNOB_BINDING",
                f"knob_bindings.{field_name}",
                f"Bound parameter {param_name!r} not found on amp {amp_item.slug!r}.",
                did_you_mean=suggest_similar(param_name, amp_item.params.keys(), limit=5),
                hint=f"at5-forge inventory inspect {amp_item.slug} --json",
            )
    for idx, geq_param in enumerate(kb.amp_geq_params):
        if amp_item is not None and amp_item.params and geq_param not in amp_item.params:
            add_issue(
                issues,
                "error",
                "INVALID_KNOB_BINDING",
                f"knob_bindings.amp_geq_params[{idx}]",
                f"Bound GEQ parameter {geq_param!r} not found on amp {amp_item.slug!r}.",
                did_you_mean=suggest_similar(geq_param, amp_item.params.keys(), limit=5),
                hint=f"at5-forge inventory inspect {amp_item.slug} --json",
            )

    def check_slot_binding(container: str, slot_idx: int | None, param_name: str | None, path: str) -> None:
        if slot_idx is None:
            return
        items = slot_map.get(container, [])
        if slot_idx >= len(items):
            add_issue(
                issues,
                "error",
                "INVALID_KNOB_SLOT",
                path,
                f"Slot index {slot_idx} exceeds {container} length ({len(items)}).",
            )
            return
        slot_item = items[slot_idx]
        if param_name and slot_item is not None and slot_item.params and param_name not in slot_item.params:
            alias_map = {k: s.has_typo_alias for k, s in slot_item.params.items() if s.has_typo_alias}
            add_issue(
                issues,
                "error",
                "INVALID_KNOB_BINDING",
                path,
                f"Bound parameter {param_name!r} not found on {slot_item.slug!r}.",
                did_you_mean=suggest_similar(param_name, slot_item.params.keys(), alias_map=alias_map, limit=5),
                hint=f"at5-forge inventory inspect {slot_item.slug} --json",
            )

    check_slot_binding(kb.gate_container, kb.gate_slot_index, kb.gate_threshold_param, "knob_bindings.gate_threshold_param")
    check_slot_binding("stomp_pre", kb.pre_drive_slot_index, kb.pre_drive_param, "knob_bindings.pre_drive_param")
    check_slot_binding(kb.post_eq_container, kb.post_eq_target_slot, None, "knob_bindings.post_eq_target_slot")
    check_slot_binding(kb.wet_mod_container, kb.wet_mod_slot_index, None, "knob_bindings.wet_mod_slot_index")
    check_slot_binding(kb.wet_reverb_container, kb.wet_reverb_slot_index, None, "knob_bindings.wet_reverb_slot_index")
