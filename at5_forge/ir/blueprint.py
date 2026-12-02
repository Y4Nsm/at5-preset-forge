"""Strict Pydantic v2 IR models for 03-at5-blueprint.yaml (single_chain_v1)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

ParamScalar = float | int | str | bool


class PresetMeta(BaseModel):
    """Metadata written into <MetaInfo> and <Preset> attributes."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    description: str = ""
    bpm: float = Field(default=120.0, ge=20.0, le=300.0)
    sound_character: str = "None"
    instrument: str = "None"
    body: str = "Solid Body"
    pickup_position: str = "Bridge"
    style: str = "None"
    artist: str = ""
    band: str = ""
    song: str = ""
    song_structure_element: str = "None"
    keywords: str = ""

    @field_validator("name")
    @classmethod
    def _validate_safe_filename(cls, value: str) -> str:
        bad = set('\\/:*?"<>|')
        if any(c in bad or ord(c) < 32 for c in value):
            raise ValueError("meta.name contains invalid filename characters")
        if value.endswith((".", " ")):
            raise ValueError("meta.name must not end with a dot or space")
        return value


class SlotSpec(BaseModel):
    """Single stomp, loop FX, or rack unit placed in a serial container slot."""

    model_config = ConfigDict(extra="forbid")

    model: str = Field(min_length=1)
    guid_override: str | None = None
    bypass: bool = False
    is_wet_fx: bool = False
    params: dict[str, ParamScalar] = Field(default_factory=dict)


class AmpSpec(BaseModel):
    """Amplifier head/combo configuration for AmpA."""

    model_config = ConfigDict(extra="forbid")

    model: str = Field(min_length=1)
    guid_override: str | None = None
    bypass: bool = False
    output_volume: float = Field(default=1.0, ge=0.0, le=4.0)
    params: dict[str, ParamScalar] = Field(default_factory=dict)


class MicSpec(BaseModel):
    """VIR microphone geometry and Studio mixer settings for Cab1 Mic1/Mic2."""

    model_config = ConfigDict(extra="forbid")

    model: str = Field(min_length=1)
    guid_override: str | None = None
    enabled: bool = True
    level_db: float = Field(default=0.0, ge=-60.0, le=12.0)
    pan: float = Field(default=0.0, ge=-1.0, le=1.0)
    mute: bool = False
    solo: bool = False
    phase_invert: bool = False
    x_axis: float = Field(default=0.0, ge=-1.0, le=1.0)
    y_axis: float = Field(default=0.0, ge=-1.0, le=1.0)
    distance: float = Field(default=0.0, ge=0.0, le=1.0)
    angle: Literal[0, 1] = 0
    speaker_index: int = Field(default=0, ge=0, le=3)


class RoomSpec(BaseModel):
    """Cabinet room ambiance selection and Studio room bus settings."""

    model_config = ConfigDict(extra="forbid")

    room: str = "Mid Studio"
    room_mic: str = "Condenser 87"
    level_db: float = Field(default=-24.0, ge=-60.0, le=12.0)
    width: float = Field(default=50.0, ge=0.0, le=100.0)
    pan: float = Field(default=0.5, ge=0.0, le=1.0)
    mute: bool = False
    solo: bool = False
    phase_invert: bool = False


class CabSpec(BaseModel):
    """Speaker cabinet, speaker models, dual VIR mics, and room settings."""

    model_config = ConfigDict(extra="forbid")

    model: str = Field(min_length=1)
    guid_override: str | None = None
    bypass: bool = False
    ir_decimation: bool = True
    speakers: list[str] = Field(default_factory=list)
    mic_0: MicSpec
    mic_1: MicSpec | None = None
    room: RoomSpec | None = None
    bus_level_db: float = Field(default=0.0, ge=-60.0, le=12.0)
    bus_pan: float = Field(default=0.5, ge=0.0, le=1.0)

    @field_validator("speakers")
    @classmethod
    def _validate_speaker_count(cls, value: list[str]) -> list[str]:
        if len(value) not in (0, 1, 2, 4):
            raise ValueError("cab.speakers must contain 0, 1, 2, or 4 speaker slugs")
        return value


class SingleChainRig(BaseModel):
    """Serial Chain11 signal topology for v1 presets."""

    model_config = ConfigDict(extra="forbid")

    input_gain: float = Field(default=1.0, ge=0.1, le=4.0)
    stomp_pre: list[SlotSpec] = Field(default_factory=list, max_length=6)
    stomp_pre_2: list[SlotSpec] = Field(default_factory=list, max_length=6)
    amp: AmpSpec
    loop_fx: list[SlotSpec] = Field(default_factory=list, max_length=4)
    cab: CabSpec
    rack_post: list[SlotSpec] = Field(default_factory=list, max_length=2)
    rack_master: list[SlotSpec] = Field(default_factory=list, max_length=6)
    di_mute: bool = True
    di_level_db: float = Field(default=-201.0, ge=-201.0, le=12.0)
    output_level: float = Field(default=1.0, ge=0.0, le=4.0)
    studio_output_pan: float = Field(default=0.5, ge=0.0, le=1.0)


class KnobBindings(BaseModel):
    """Explicit canonical parameter bindings for automated Dry-Core/Wet-Rig calibration."""

    model_config = ConfigDict(extra="forbid")

    gate_container: Literal["stomp_pre", "stomp_pre_2", "rack_master"] = "stomp_pre"
    gate_slot_index: int | None = Field(default=None, ge=0, le=5)
    gate_threshold_param: str | None = None
    pre_drive_slot_index: int | None = Field(default=None, ge=0, le=5)
    pre_drive_param: str | None = None
    amp_gain_param: str | None = None
    amp_bass_param: str | None = None
    amp_mid_param: str | None = None
    amp_treble_param: str | None = None
    amp_presence_param: str | None = None
    amp_master_param: str | None = None
    post_eq_container: Literal["rack_post", "rack_master"] = "rack_master"
    post_eq_target_slot: int | None = Field(default=None, ge=0, le=5)
    amp_geq_params: list[str] = Field(default_factory=list)
    wet_mod_container: Literal["stomp_pre", "stomp_pre_2", "loop_fx", "rack_post", "rack_master"] = "rack_master"
    wet_mod_slot_index: int | None = Field(default=None, ge=0, le=5)
    wet_reverb_container: Literal["loop_fx", "rack_post", "rack_master"] = "rack_master"
    wet_reverb_slot_index: int | None = Field(default=None, ge=0, le=5)


class PresetBlueprint(BaseModel):
    """Root blueprint contract parsed from 03-at5-blueprint.yaml."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    topology: Literal["single_chain_v1"] = "single_chain_v1"
    required_tier: Literal["cs_free", "max", "collection", "custom"] = "cs_free"
    meta: PresetMeta
    rig: SingleChainRig
    knob_bindings: KnobBindings = Field(default_factory=KnobBindings)


def load_blueprint_yaml(path: Path) -> PresetBlueprint:
    """Load and validate a PresetBlueprint YAML file."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return PresetBlueprint.model_validate(data)
