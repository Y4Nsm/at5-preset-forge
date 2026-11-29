"""Empirical schema, container, and Phase 0 DSP/runtime constants for AmpliTube 5."""

from __future__ import annotations

from typing import Final

# Sentinel GUID representing an empty stomp/rack/loop slot in AmpliTube 5 XML.
EMPTY_SLOT_GUID: Final[str] = "773b8ea7-b54a-4a3c-99df-ffbbf6d29271"

PRESET_SCHEMA_VERSION: Final[str] = "2"
PRESET_FORMAT: Final[str] = "at5p"

# Canonical 27 top-level child tags of an AmpliTube 5 <Preset>/<Program> XML document.
AT5_ROOT_CHILD_TAGS: Final[tuple[str, ...]] = (
    "Chain",
    "Input",
    "Tuner",
    "StompA1",
    "StompA2",
    "StompStereo",
    "StompB1",
    "StompB2",
    "StompB3",
    "AmpA",
    "AmpB",
    "AmpC",
    "LoopFxA",
    "LoopFxB",
    "LoopFxC",
    "CabA",
    "CabB",
    "CabC",
    "Studio",
    "RackA",
    "RackB",
    "RackC",
    "RackDI",
    "RackMaster",
    "Output",
    "MidiAssignments",
    "MetaInfo",
)

# Exact slot capacities per container; all containers use Stomp0..Stomp{N-1} attribute keys.
CONTAINER_SLOT_COUNTS: Final[dict[str, int]] = {
    "StompA1": 6,
    "StompA2": 6,
    "StompB1": 6,
    "StompB2": 6,
    "StompB3": 6,
    "StompStereo": 3,
    "LoopFxA": 4,
    "LoopFxB": 4,
    "LoopFxC": 4,
    "RackA": 2,
    "RackB": 2,
    "RackC": 2,
    "RackDI": 2,
    "RackMaster": 6,
}

SLOT_ATTR_PREFIX: Final[str] = "Stomp"

# Exact 100-attribute schema for Version="2" <Studio>.
STUDIO_V2_ATTRS: Final[tuple[str, ...]] = (
    "Bypass",
    "Mute",
    "OutputVolume",
    "OutputPan",
    "DI_Level",
    "DI_Pan",
    "DI_Mute",
    "DI_Solo",
    "DI_Phase",
    "DI_PhaseDelay",
    *(
        f"{cab}_{suffix}"
        for cab in ("Cab1", "Cab2", "Cab3")
        for suffix in (
            "Mic1_Level",
            "Mic1_Pan",
            "Mic1_Mute",
            "Mic1_Solo",
            "Mic1_Phase",
            "Mic2_Level",
            "Mic2_Pan",
            "Mic2_Mute",
            "Mic2_Solo",
            "Mic2_Phase",
            "Room_Level",
            "Room_Width",
            "Room_Mute",
            "Room_Solo",
            "Room_Phase",
            "Bus_Level",
            "Bus_Pan",
            "Bus_Mute",
            "Bus_Solo",
            "Bus_Phase",
        )
    ),
    *(
        f"{cab}_{leslie}"
        for cab in ("Cab1", "Cab2", "Cab3")
        for leslie in (
            "Leslie_Horn_Level",
            "Leslie_Horn_Width",
            "Leslie_Horn_Mute",
            "Leslie_Horn_Solo",
            "Leslie_Horn_Phase",
            "Leslie_Drum_Level",
            "Leslie_Drum_Width",
            "Leslie_Drum_Mute",
            "Leslie_Drum_Solo",
            "Leslie_Drum_Phase",
        )
    ),
)

# Pan conventions verified empirically in Gate 0.1.
STUDIO_MIC_PAN_RANGE: Final[tuple[float, float]] = (-1.0, 1.0)
STUDIO_MIC_PAN_CENTER: Final[float] = 0.0
STUDIO_BUS_PAN_RANGE: Final[tuple[float, float]] = (0.0, 1.0)
STUDIO_BUS_PAN_CENTER: Final[float] = 0.5

# Phase 0 empirical VST3 runtime & DSP constants.
REPORTED_LATENCY_SAMPLES: Final[int] = 7
SETTLE_MIN_WIN32_PUMP_S: Final[float] = 1.5
SETTLE_MAX_WAIT_S: Final[float] = 4.5
SETTLE_CONVERGENCE_TOL: Final[float] = 1e-4
RENDER_FLUSH_SILENCE_S: Final[float] = 0.5
CANARY_PRE_FLUSH_S: Final[float] = 2.0
CANARY_SILENCE_S: Final[float] = 10.0
CANARY_PEAK_THRESHOLD_DBFS: Final[float] = -45.0
CANARY_FLATNESS_THRESHOLD: Final[float] = 0.6

VIR_ANGLE_DISCRETE_VALUES: Final[tuple[int, int]] = (0, 1)
VIR_COARSE_STEP: Final[float] = 0.06
VIR_FINE_STEP: Final[float] = 0.03
LFO_MIN_INTEGRATION_S: Final[float] = 2.5

# Presets.db lookup table defaults verified in Gate 0.7.
DB_INSTRUMENT_ELECTRIC_GUITAR: Final[int] = 2
DB_LOOKUP_NONE: Final[int] = 1

# DI pickup peak anchors (99th percentile on active power_chord_sustain).
PICKUP_ANCHOR_PEAK_DBFS: Final[dict[str, float]] = {
    "single_coil_vintage": -12.0,
    "humbucker_paf": -8.0,
    "humbucker_high_output": -5.0,
    "active_emg": -3.5,
}
