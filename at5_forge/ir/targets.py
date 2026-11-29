"""Strict Pydantic v2 models for 02-spec-targets.yaml (8-band Parseval & Dry/Wet gates)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

PresetClass = Literal["clean", "crunch", "high_gain", "lead"]
PickupClass = Literal["single_coil_vintage", "humbucker_paf", "humbucker_high_output", "active_emg"]


class BandRange(BaseModel):
    """Acceptable relative band energy percentage/dB range for one Parseval band."""

    model_config = ConfigDict(extra="forbid")

    min_db: float
    max_db: float


class SpectralTargets(BaseModel):
    """8 contiguous Parseval bands spanning 20 Hz to 20 kHz."""

    model_config = ConfigDict(extra="forbid")

    sub_rumble: BandRange = Field(default_factory=lambda: BandRange(min_db=-45.0, max_db=-16.0))
    thump_fundamental: BandRange = Field(default_factory=lambda: BandRange(min_db=-18.0, max_db=-4.0))
    low_mid_mud: BandRange = Field(default_factory=lambda: BandRange(min_db=-18.0, max_db=-5.0))
    body_honk: BandRange = Field(default_factory=lambda: BandRange(min_db=-14.0, max_db=-3.0))
    mid_bark: BandRange = Field(default_factory=lambda: BandRange(min_db=-12.0, max_db=-2.0))
    presence_bite: BandRange = Field(default_factory=lambda: BandRange(min_db=-16.0, max_db=-4.0))
    fizz_zone: BandRange = Field(default_factory=lambda: BandRange(min_db=-36.0, max_db=-12.0))
    ultrasonic_air: BandRange = Field(default_factory=lambda: BandRange(min_db=-90.0, max_db=-32.0))


class DryCoreTargets(BaseModel):
    """Hard and soft DSP targets for Stages 1-2 (Dry-Core pass)."""

    model_config = ConfigDict(extra="forbid")

    fizz_to_bite_max_db: float = Field(default=-6.0, le=0.0)
    whistle_prominence_max_db: float = Field(default=6.0, gt=0.0)
    flub_ratio_max: float = Field(default=1.45, gt=0.0)
    cr_eff_min: float = Field(default=1.5, ge=1.0)
    cr_eff_max: float = Field(default=6.0, ge=1.0)
    silence_floor_max_dbfs: float = Field(default=-55.0, le=-20.0)
    gate_cliff_max_drop_db_15ms: float = Field(default=25.0, gt=0.0)
    schroeder_r2_min: float = Field(default=0.85, ge=0.0, le=1.0)


class WetRigTargets(BaseModel):
    """Wet-Rig audit targets for Stage 3 with modulation/time FX re-enabled."""

    model_config = ConfigDict(extra="forbid")

    mono_correlation_min: float = Field(default=-0.15, ge=-1.0, le=1.0)
    true_peak_max_dbtp: float = Field(default=-1.0, le=0.0)
    drr_min_db: float = Field(default=2.0)
    drr_max_db: float = Field(default=30.0)


class TargetsSpec(BaseModel):
    """Root DSP specification targets loaded from 02-spec-targets.yaml."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    preset_class: PresetClass = "crunch"
    pickup_class: PickupClass = "humbucker_paf"
    tuning_root_hz: float = Field(default=82.41, ge=30.0, le=200.0)
    max_warnings: int = Field(default=3, ge=0)
    spectral: SpectralTargets = Field(default_factory=SpectralTargets)
    dry_core: DryCoreTargets = Field(default_factory=DryCoreTargets)
    wet_rig: WetRigTargets = Field(default_factory=WetRigTargets)


def load_targets_yaml(path: Path) -> TargetsSpec:
    """Load and validate a TargetsSpec YAML file."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return TargetsSpec.model_validate(data)
