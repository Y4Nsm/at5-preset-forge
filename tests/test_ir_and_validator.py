"""Tests for Pydantic v2 IR schemas, packaged templates, and cross-checking validator."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from at5_forge.inventory.models import GearItem, InventoryDocument, ParamSpec
from at5_forge.ir.blueprint import PresetBlueprint, SlotSpec, load_blueprint_yaml
from at5_forge.ir.targets import load_targets_yaml
from at5_forge.ir.validator import validate_blueprint
from at5_forge.templates import scaffold_preset_workspace


def _make_sample_inventory(*, authorized_amp: bool | None = True) -> InventoryDocument:
    return InventoryDocument(
        generated_at="2026-11-29T00:00:00Z",
        items={
            "overscream": GearItem(
                slug="overscream",
                display_name="OverScream",
                category="stomp",
                guid="00000000-0000-0000-0000-000000000050",
                authorized=True,
                params={
                    "Bypass": ParamSpec(key="Bypass", value_type="bool", min_val=0.0, max_val=1.0),
                    "Drive": ParamSpec(key="Drive", value_type="float", min_val=0.0, max_val=10.0),
                    "Level": ParamSpec(key="Level", value_type="float", min_val=0.0, max_val=10.0),
                    "Tone": ParamSpec(key="Tone", value_type="float", min_val=0.0, max_val=10.0),
                },
            ),
            "brit-8000": GearItem(
                slug="brit-8000",
                display_name="Brit 8000",
                category="amp",
                guid="00000000-0000-0000-0000-000000000010",
                authorized=authorized_amp,
                params={
                    "Sensitivity_JCM800AT4": ParamSpec(key="Sensitivity_JCM800AT4", min_val=0.0, max_val=1.0),
                    "PreAmp_JCM800AT4": ParamSpec(key="PreAmp_JCM800AT4", min_val=0.0, max_val=10.0),
                    "Bass_JCM800AT4": ParamSpec(key="Bass_JCM800AT4", min_val=0.0, max_val=10.0),
                    "Middle_JCM800AT4": ParamSpec(key="Middle_JCM800AT4", min_val=0.0, max_val=10.0),
                    "Treble_JCM800AT4": ParamSpec(key="Treble_JCM800AT4", min_val=0.0, max_val=10.0),
                    "Presence_JCM800AT4": ParamSpec(key="Presence_JCM800AT4", min_val=0.0, max_val=10.0),
                    "Master_JCM800AT4": ParamSpec(key="Master_JCM800AT4", min_val=0.0, max_val=10.0),
                },
            ),
            "4x12-brit-8000": GearItem(
                slug="4x12-brit-8000",
                display_name="4x12 Brit 8000",
                category="cab",
                guid="00000000-0000-0000-0000-000000000020",
            ),
            "brit-green": GearItem(
                slug="brit-green",
                display_name="Brit Green",
                category="speaker",
                guid="00000000000000000000000000000030",
            ),
            "dynamic-57": GearItem(
                slug="dynamic-57",
                display_name="Dynamic 57",
                category="mic",
                guid="00000000-0000-0000-0000-000000000040",
            ),
            "mid-studio": GearItem(
                slug="mid-studio",
                display_name="Mid Studio",
                category="room",
                guid="Mid Studio",
            ),
            "condenser-87-room-mic": GearItem(
                slug="condenser-87-room-mic",
                display_name="Condenser 87",
                category="room_mic",
                guid="00000000-0000-0000-0000-000000000080",
            ),
            "limiter-rack": GearItem(
                slug="limiter-rack",
                display_name="Limiter Rack",
                category="rack",
                guid="00000000-0000-0000-0000-000000000060",
                params={
                    "Bypass": ParamSpec(key="Bypass", value_type="bool", min_val=0.0, max_val=1.0),
                    "Output": ParamSpec(key="Output", min_val=0.0, max_val=40.0),
                    "PealReduction": ParamSpec(
                        key="PealReduction", min_val=0.0, max_val=40.0, has_typo_alias="PeakReduction"
                    ),
                },
            ),
        },
    )


def test_packaged_templates_parse_and_validate(tmp_path: Path) -> None:
    files = scaffold_preset_workspace(tmp_path / "ws", "BritCrunch")
    assert len(files) == 5
    assert (tmp_path / "ws" / "00-session-log.md").is_file()
    bp = load_blueprint_yaml(tmp_path / "ws" / "03-at5-blueprint.yaml")
    targets = load_targets_yaml(tmp_path / "ws" / "02-spec-targets.yaml")
    assert bp.meta.name == "BritCrunch"
    assert targets.preset_class == "crunch"

    res = validate_blueprint(bp, _make_sample_inventory())
    assert res.ok is True
    assert res.errors == []


def test_blueprint_enforces_vir_angle_pan_and_speaker_counts(tmp_path: Path) -> None:
    scaffold_preset_workspace(tmp_path / "ws", "Test")
    bp = load_blueprint_yaml(tmp_path / "ws" / "03-at5-blueprint.yaml")
    raw = bp.model_dump()

    bad_angle = dict(raw)
    bad_angle["rig"] = dict(raw["rig"])
    bad_angle["rig"]["cab"] = dict(raw["rig"]["cab"])
    bad_angle["rig"]["cab"]["mic_0"] = {**raw["rig"]["cab"]["mic_0"], "angle": 0.5}
    with pytest.raises(ValidationError):
        PresetBlueprint.model_validate(bad_angle)

    bad_speakers = dict(raw)
    bad_speakers["rig"] = dict(raw["rig"])
    bad_speakers["rig"]["cab"] = {**raw["rig"]["cab"], "speakers": ["a", "b"]}
    with pytest.raises(ValidationError):
        PresetBlueprint.model_validate(bad_speakers)


def test_validator_catches_typos_unlicensed_and_di_warning(tmp_path: Path) -> None:
    scaffold_preset_workspace(tmp_path / "ws", "TypoTest")
    bp = load_blueprint_yaml(tmp_path / "ws" / "03-at5-blueprint.yaml")
    bp.rig.di_mute = False
    bp.rig.rack_master.append(SlotSpec(model="limiter-rack", params={"PeakReduction": 18.0}))
    bp = PresetBlueprint.model_validate(bp.model_dump())

    res = validate_blueprint(bp, _make_sample_inventory(authorized_amp=False))
    assert res.ok is False
    codes = {e.code for e in res.errors}
    assert "UNLICENSED_GEAR" in codes
    assert "UNKNOWN_PARAM" in codes
    param_err = next(e for e in res.errors if e.code == "UNKNOWN_PARAM")
    assert param_err.did_you_mean[0] == "PealReduction"
    assert "at5-forge inventory inspect limiter-rack --json" == param_err.hint
    assert any(w.code == "DI_UNMUTED" for w in res.warnings)


def test_validator_catches_category_mismatch_oob_params_and_invalid_bindings(tmp_path: Path) -> None:
    scaffold_preset_workspace(tmp_path / "ws", "ChecksEdge")
    bp = load_blueprint_yaml(tmp_path / "ws" / "03-at5-blueprint.yaml")
    inv = _make_sample_inventory(authorized_amp=True)

    d = bp.model_dump()
    # Out-of-range amp param + unknown slug + category mismatch + invalid knob bindings
    d["rig"]["amp"]["params"]["PreAmp_JCM800AT4"] = 99.0
    d["rig"]["stomp_pre"] = [
        {"model": "brit-8000", "params": {}},  # amp slug inside stomp container!
        {"model": "missing-gear-slug", "params": {}},
        {"model": "custom-rack", "guid_override": "00000000-0000-0000-0000-000000000999", "params": {}},
    ]
    d["knob_bindings"]["amp_bass_param"] = "NonExistentBass"
    d["knob_bindings"]["pre_drive_slot_index"] = 0
    d["knob_bindings"]["pre_drive_param"] = "NonExistentDrive"
    d["knob_bindings"]["gate_slot_index"] = 5

    res = validate_blueprint(PresetBlueprint.model_validate(d), inv)
    assert res.ok is False
    codes = {e.code for e in res.errors}
    assert {"CATEGORY_MISMATCH", "UNKNOWN_GEAR_SLUG", "INVALID_KNOB_BINDING", "INVALID_KNOB_SLOT"} <= codes
    assert any(w.code == "PARAM_OUT_OF_OBSERVED_RANGE" for w in res.warnings)

    # Also trigger INVALID_KNOB_BINDING on a valid stomp slot
    d2 = bp.model_dump()
    d2["knob_bindings"]["pre_drive_param"] = "WrongDriveKey"
    res2 = validate_blueprint(PresetBlueprint.model_validate(d2), inv)
    assert any(e.code == "INVALID_KNOB_BINDING" for e in res2.errors)
