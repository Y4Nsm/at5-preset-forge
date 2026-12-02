"""Cross-checking validator for PresetBlueprint against local inventory.json."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from at5_forge.inventory.models import InventoryDocument
from at5_forge.ir.blueprint import PresetBlueprint
from at5_forge.ir.checks import (
    ValidationIssue,
    add_issue,
    check_knob_bindings,
    check_params,
    check_slot_list,
    resolve_and_check_item,
)


class ValidationResult(BaseModel):
    """Structured validation summary returned to CLI, compiler, and MCP."""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    errors: list[ValidationIssue] = Field(default_factory=list)
    warnings: list[ValidationIssue] = Field(default_factory=list)
    infos: list[ValidationIssue] = Field(default_factory=list)


def validate_blueprint(
    bp: PresetBlueprint,
    inventory: InventoryDocument | None = None,
    *,
    allow_unlicensed: bool = False,
) -> ValidationResult:
    """Validate blueprint structural rules and (when provided) inventory slugs/params/bindings."""
    issues: list[ValidationIssue] = []

    if not bp.rig.di_mute:
        add_issue(
            issues,
            "warning",
            "DI_UNMUTED",
            "rig.di_mute",
            "Clean DI bleed is active in Studio (di_mute=false); normally keep di_mute=true for amp-only tone.",
        )
    if bp.required_tier != "cs_free":
        add_issue(
            issues,
            "warning",
            "PAID_TIER_PRESET",
            "required_tier",
            f"Blueprint declares required_tier={bp.required_tier!r}; users without that collection may hear demo noise.",
        )
    if not bp.rig.cab.speakers:
        add_issue(
            issues,
            "warning",
            "EMPTY_CAB_SPEAKERS",
            "rig.cab.speakers",
            "rig.cab.speakers is empty; AmpliTube 5 rejects EMPTY_SLOT_GUID in SpeakerModel0..3 and falls back to Brit 80. Specify an explicit speaker slug.",
        )
    if bp.rig.cab.room is not None and abs(bp.rig.cab.room.pan - 0.5) > 1e-6:
        add_issue(
            issues,
            "warning",
            "ROOM_PAN_IGNORED",
            "rig.cab.room.pan",
            "AmpliTube 5 Version='2' <Studio> schema has no Cab1_Room_Pan attribute; non-center room.pan is ignored.",
        )

    if inventory is not None:
        amp_item = resolve_and_check_item(
            inventory,
            bp.rig.amp.model,
            ("amp",),
            "rig.amp.model",
            issues,
            allow_unlicensed=allow_unlicensed,
            guid_override=bp.rig.amp.guid_override,
        )
        check_params(amp_item, dict(bp.rig.amp.params), "rig.amp", issues)

        resolve_and_check_item(
            inventory,
            bp.rig.cab.model,
            ("cab",),
            "rig.cab.model",
            issues,
            allow_unlicensed=allow_unlicensed,
            guid_override=bp.rig.cab.guid_override,
        )
        for idx, spk_slug in enumerate(bp.rig.cab.speakers):
            resolve_and_check_item(
                inventory,
                spk_slug,
                ("speaker",),
                f"rig.cab.speakers[{idx}]",
                issues,
                allow_unlicensed=allow_unlicensed,
            )
        resolve_and_check_item(
            inventory,
            bp.rig.cab.mic_0.model,
            ("mic",),
            "rig.cab.mic_0.model",
            issues,
            allow_unlicensed=allow_unlicensed,
            guid_override=bp.rig.cab.mic_0.guid_override,
        )
        if bp.rig.cab.mic_1 is not None:
            resolve_and_check_item(
                inventory,
                bp.rig.cab.mic_1.model,
                ("mic",),
                "rig.cab.mic_1.model",
                issues,
                allow_unlicensed=allow_unlicensed,
                guid_override=bp.rig.cab.mic_1.guid_override,
            )
        if bp.rig.cab.room is not None:
            resolve_and_check_item(
                inventory,
                bp.rig.cab.room.room,
                ("room",),
                "rig.cab.room.room",
                issues,
                allow_unlicensed=allow_unlicensed,
            )
            resolve_and_check_item(
                inventory,
                bp.rig.cab.room.room_mic,
                ("room_mic",),
                "rig.cab.room.room_mic",
                issues,
                allow_unlicensed=allow_unlicensed,
            )

        slot_map = {
            "stomp_pre": check_slot_list(
                inventory, bp.rig.stomp_pre, ("stomp",), "rig.stomp_pre", issues, allow_unlicensed=allow_unlicensed
            ),
            "stomp_pre_2": check_slot_list(
                inventory, bp.rig.stomp_pre_2, ("stomp",), "rig.stomp_pre_2", issues, allow_unlicensed=allow_unlicensed
            ),
            "loop_fx": check_slot_list(
                inventory,
                bp.rig.loop_fx,
                ("loop_fx", "stomp", "rack"),
                "rig.loop_fx",
                issues,
                allow_unlicensed=allow_unlicensed,
            ),
            "rack_post": check_slot_list(
                inventory, bp.rig.rack_post, ("rack", "stomp"), "rig.rack_post", issues, allow_unlicensed=allow_unlicensed
            ),
            "rack_master": check_slot_list(
                inventory,
                bp.rig.rack_master,
                ("rack", "stomp"),
                "rig.rack_master",
                issues,
                allow_unlicensed=allow_unlicensed,
            ),
        }
        check_knob_bindings(bp, amp_item, slot_map, issues)

    errors = [i for i in issues if i.severity == "error"]
    warnings = [i for i in issues if i.severity == "warning"]
    infos = [i for i in issues if i.severity == "info"]
    return ValidationResult(ok=len(errors) == 0, errors=errors, warnings=warnings, infos=infos)
