"""JSON Schema tool definitions for all 11 at5-forge-mcp tools."""

from __future__ import annotations

from typing import Any

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "at5_inventory_query",
        "description": "Progressive 3-level query over local AmpliTube 5 inventory.json (summary, search, or single-slug inspect).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["summary", "search", "inspect"]},
                "category": {"type": "string"},
                "query": {"type": "string"},
                "slug": {"type": "string"},
                "licensed_only": {"type": "boolean", "default": False},
                "limit": {"type": "integer", "default": 15},
                "inventory_path": {"type": "string"},
            },
            "required": ["mode"],
        },
    },
    {
        "name": "at5_new_preset",
        "description": "Scaffold a new preset engineering workspace (00-session-log.md, 01-research.md, 02-spec-targets.yaml, 03-at5-blueprint.yaml, 04-calibration-log.md).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "dest_dir": {"type": "string"},
                "name": {"type": "string"},
                "preset_class": {"type": "string", "enum": ["clean", "crunch", "high_gain", "lead"]},
                "pickup_class": {
                    "type": "string",
                    "enum": ["single_coil_vintage", "humbucker_paf", "humbucker_high_output", "active_emg"],
                },
            },
            "required": ["dest_dir", "name"],
        },
    },
    {
        "name": "at5_validate",
        "description": "Validate 03-at5-blueprint.yaml or 02-spec-targets.yaml (schema-only or cross-checked against inventory.json with did_you_mean).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "schema_only": {"type": "boolean", "default": False},
                "is_targets": {"type": "boolean", "default": False},
                "inventory_path": {"type": "string"},
                "allow_unlicensed": {"type": "boolean", "default": False},
            },
            "required": ["path"],
        },
    },
    {
        "name": "at5_compile_or_install",
        "description": "Compile a validated blueprint YAML into Version='2' .at5p and optionally install atomically into Presets/ + Presets.db.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "blueprint_path": {"type": "string"},
                "out_path": {"type": "string"},
                "install": {"type": "boolean", "default": False},
                "subfolder": {"type": "string", "default": "at5-preset-forge"},
                "inventory_path": {"type": "string"},
                "db_path": {"type": "string"},
                "no_db": {"type": "boolean", "default": False},
                "verify_boot": {"type": "boolean", "default": False},
                "vst3_path": {"type": "string"},
                "mock": {"type": "boolean", "default": False},
                "allow_unlicensed": {"type": "boolean", "default": False},
            },
            "required": ["blueprint_path"],
        },
    },
    {
        "name": "at5_profile_reference",
        "description": "Analyze a reference guitar stem WAV/FLAC (double-track L/R aware, 1/2-oct LSD, Wet-FX coherence/LFO/RT60, bleed alerts).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "audio_path": {"type": "string"},
                "tuning_root_hz": {"type": "number", "default": 82.41},
                "out_json_path": {"type": "string"},
            },
            "required": ["audio_path"],
        },
    },
    {
        "name": "at5_auto_test",
        "description": "Run DSP testbench evaluation and optional Dry-Core -> Wet-Rig calibration via isolated VST3/mock daemon (supports async_job=true).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target_path": {"type": "string"},
                "calibrate": {"type": "boolean", "default": False},
                "mock": {"type": "boolean", "default": False},
                "targets_path": {"type": "string"},
                "di_path": {"type": "string"},
                "manifest_path": {"type": "string"},
                "ref_path": {"type": "string"},
                "guide_by_ref": {"type": "boolean", "default": False},
                "async_job": {"type": "boolean", "default": False},
                "inventory_path": {"type": "string"},
                "vst3_path": {"type": "string"},
                "state_dir": {"type": "string"},
                "write_blueprint": {"type": "boolean", "default": False},
                "allow_unlicensed": {"type": "boolean", "default": False},
                "out_dir": {"type": "string"},
            },
            "required": ["target_path"],
        },
    },
    {
        "name": "at5_job_status",
        "description": "Poll status and final result of an asynchronous at5_auto_test job.",
        "inputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "string"}},
            "required": ["job_id"],
        },
    },
    {
        "name": "at5_probe_auth",
        "description": "Run isolated VST3/mock demo-hiss canary probe and parameter reflection over specific inventory slugs or categories.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "slugs": {"type": "array", "items": {"type": "string"}},
                "category": {"type": "string"},
                "limit": {"type": "integer"},
                "inventory_path": {"type": "string"},
                "mock": {"type": "boolean", "default": False},
                "vst3_path": {"type": "string"},
                "state_dir": {"type": "string"},
                "merge_reflected_params": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "at5_render_preview",
        "description": "Render a 24-bit stereo WAV preview from a blueprint or on-disk .at5p preset for human A/B listening.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "blueprint_path": {"type": "string"},
                "at5p_path": {"type": "string"},
                "out_wav_path": {"type": "string"},
                "di_path": {"type": "string"},
                "pickup_class": {"type": "string", "default": "humbucker_paf"},
                "inventory_path": {"type": "string"},
                "mock": {"type": "boolean", "default": False},
                "vst3_path": {"type": "string"},
                "state_dir": {"type": "string"},
                "allow_unlicensed": {"type": "boolean", "default": False},
            },
            "required": ["out_wav_path"],
        },
    },
    {
        "name": "at5_daemon_control",
        "description": "Inspect, start, stop, or restart the persistent isolated VST3/mock render daemon.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["status", "start", "stop", "restart"]},
                "mock": {"type": "boolean", "default": False},
                "vst3_path": {"type": "string"},
                "state_dir": {"type": "string"},
                "max_reloads": {"type": "integer", "default": 25},
            },
            "required": ["action"],
        },
    },
    {
        "name": "at5_verify_install",
        "description": "Verify an installed .at5p with a cold VST3 boot check, Presets.db PRAGMA integrity_check, optional 1:1 XML diff, and optional DSP audit.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "at5p_path": {"type": "string"},
                "blueprint_path": {"type": "string"},
                "db_path": {"type": "string"},
                "inventory_path": {"type": "string"},
                "targets_path": {"type": "string"},
                "mock": {"type": "boolean", "default": False},
                "vst3_path": {"type": "string"},
                "run_dsp_audit": {"type": "boolean", "default": False},
            },
            "required": ["at5p_path"],
        },
    },
]
