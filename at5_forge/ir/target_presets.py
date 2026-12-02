"""Class-specific default 02-spec-targets presets respecting Anti-Goodhart hard limits."""

from __future__ import annotations

from at5_forge.ir.targets import (
    BandRange,
    DryCoreTargets,
    PickupClass,
    PresetClass,
    SpectralTargets,
    TargetsSpec,
    WetRigTargets,
)

_CLASS_SPECTRAL: dict[PresetClass, SpectralTargets] = {
    "clean": SpectralTargets(
        sub_rumble=BandRange(min_db=-52.0, max_db=-20.0),
        thump_fundamental=BandRange(min_db=-19.0, max_db=-6.0),
        low_mid_mud=BandRange(min_db=-18.0, max_db=-6.5),
        body_honk=BandRange(min_db=-14.0, max_db=-4.0),
        mid_bark=BandRange(min_db=-12.0, max_db=-3.0),
        presence_bite=BandRange(min_db=-14.0, max_db=-4.0),
        fizz_zone=BandRange(min_db=-36.0, max_db=-12.0),
        ultrasonic_air=BandRange(min_db=-90.0, max_db=-32.0),
    ),
    "crunch": SpectralTargets(
        sub_rumble=BandRange(min_db=-48.0, max_db=-18.0),
        thump_fundamental=BandRange(min_db=-18.0, max_db=-4.0),
        low_mid_mud=BandRange(min_db=-18.0, max_db=-5.0),
        body_honk=BandRange(min_db=-14.0, max_db=-3.0),
        mid_bark=BandRange(min_db=-12.0, max_db=-2.0),
        presence_bite=BandRange(min_db=-15.0, max_db=-4.0),
        fizz_zone=BandRange(min_db=-36.0, max_db=-12.0),
        ultrasonic_air=BandRange(min_db=-90.0, max_db=-32.0),
    ),
    "high_gain": SpectralTargets(
        sub_rumble=BandRange(min_db=-50.0, max_db=-18.0),
        thump_fundamental=BandRange(min_db=-16.0, max_db=-4.0),
        low_mid_mud=BandRange(min_db=-20.0, max_db=-6.0),
        body_honk=BandRange(min_db=-14.0, max_db=-4.0),
        mid_bark=BandRange(min_db=-12.0, max_db=-2.0),
        presence_bite=BandRange(min_db=-14.0, max_db=-3.5),
        fizz_zone=BandRange(min_db=-34.0, max_db=-11.0),
        ultrasonic_air=BandRange(min_db=-90.0, max_db=-32.0),
    ),
    "lead": SpectralTargets(
        sub_rumble=BandRange(min_db=-52.0, max_db=-20.0),
        thump_fundamental=BandRange(min_db=-18.0, max_db=-5.0),
        low_mid_mud=BandRange(min_db=-18.0, max_db=-5.5),
        body_honk=BandRange(min_db=-13.0, max_db=-3.0),
        mid_bark=BandRange(min_db=-10.0, max_db=-1.5),
        presence_bite=BandRange(min_db=-14.0, max_db=-3.5),
        fizz_zone=BandRange(min_db=-35.0, max_db=-12.0),
        ultrasonic_air=BandRange(min_db=-90.0, max_db=-32.0),
    ),
}

_CLASS_DRY: dict[PresetClass, DryCoreTargets] = {
    "clean": DryCoreTargets(
        fizz_to_bite_max_db=-6.0,
        whistle_prominence_max_db=6.0,
        flub_ratio_max=1.45,
        cr_eff_min=1.0,
        cr_eff_max=3.5,
        silence_floor_max_dbfs=-55.0,
        gate_cliff_max_drop_db_15ms=25.0,
        schroeder_r2_min=0.85,
    ),
    "crunch": DryCoreTargets(
        fizz_to_bite_max_db=-6.0,
        whistle_prominence_max_db=6.0,
        flub_ratio_max=1.45,
        cr_eff_min=1.4,
        cr_eff_max=6.0,
        silence_floor_max_dbfs=-50.0,
        gate_cliff_max_drop_db_15ms=25.0,
        schroeder_r2_min=0.85,
    ),
    "high_gain": DryCoreTargets(
        fizz_to_bite_max_db=-5.5,
        whistle_prominence_max_db=6.0,
        flub_ratio_max=1.35,
        cr_eff_min=1.6,
        cr_eff_max=6.5,
        silence_floor_max_dbfs=-48.0,
        gate_cliff_max_drop_db_15ms=25.0,
        schroeder_r2_min=0.85,
    ),
    "lead": DryCoreTargets(
        fizz_to_bite_max_db=-6.0,
        whistle_prominence_max_db=6.0,
        flub_ratio_max=1.4,
        cr_eff_min=1.5,
        cr_eff_max=6.0,
        silence_floor_max_dbfs=-50.0,
        gate_cliff_max_drop_db_15ms=25.0,
        schroeder_r2_min=0.85,
    ),
}

_CLASS_WET: dict[PresetClass, WetRigTargets] = {
    "clean": WetRigTargets(mono_correlation_min=-0.15, true_peak_max_dbtp=-1.0, drr_min_db=3.0, drr_max_db=22.0),
    "crunch": WetRigTargets(mono_correlation_min=-0.15, true_peak_max_dbtp=-1.0, drr_min_db=2.0, drr_max_db=30.0),
    "high_gain": WetRigTargets(mono_correlation_min=-0.15, true_peak_max_dbtp=-1.0, drr_min_db=6.0, drr_max_db=35.0),
    "lead": WetRigTargets(mono_correlation_min=-0.15, true_peak_max_dbtp=-1.0, drr_min_db=2.0, drr_max_db=24.0),
}


def build_default_targets(
    preset_class: PresetClass = "crunch",
    pickup_class: PickupClass = "humbucker_paf",
) -> TargetsSpec:
    """Build class-calibrated default TargetsSpec obeying all Anti-Goodhart limits."""
    return TargetsSpec(
        preset_class=preset_class,
        pickup_class=pickup_class,
        spectral=_CLASS_SPECTRAL[preset_class].model_copy(deep=True),
        dry_core=_CLASS_DRY[preset_class].model_copy(deep=True),
        wet_rig=_CLASS_WET[preset_class].model_copy(deep=True),
    )
