"""MCP tool definitions and dispatcher for the 6 progressive at5-preset-forge tools."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from at5_forge.calibrate.runner import run_calibration_pipeline
from at5_forge.cli.calibrate_cmds import _describe_di_source, _load_di_for_run, _resolve_workspace_files
from at5_forge.compiler.compile_at5p import compile_blueprint_to_file, compile_blueprint_to_xml
from at5_forge.dsp.profile_ref import profile_reference_file
from at5_forge.inventory.models import GearCategory, InventoryDocument, load_inventory
from at5_forge.inventory.query import (
    inventory_inspect,
    inventory_search,
    inventory_summary,
)
from at5_forge.ir.blueprint import load_blueprint_yaml
from at5_forge.ir.targets import load_targets_yaml
from at5_forge.ir.validator import validate_blueprint
from at5_forge.paths import resolve_paths
from at5_forge.templates import scaffold_preset_workspace
from at5_forge.vst3.daemon import DaemonClient, DaemonServer
from at5_forge.vst3.db_sync import install_preset_to_amplitube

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
                "allow_unlicensed": {"type": "boolean", "default": False},
            },
            "required": ["blueprint_path"],
        },
    },
    {
        "name": "at5_profile_reference",
        "description": "Analyze a reference guitar stem WAV/FLAC (double-track L/R aware, 1/2-oct LSD envelope, stem bleed alerts).",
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
        "description": "Run DSP testbench evaluation and optional Dry-Core -> Wet-Rig calibration via isolated VST3/mock daemon.",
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
]


def _load_inv(inventory_path: str | None) -> InventoryDocument:
    paths = resolve_paths()
    inv = Path(inventory_path) if inventory_path else paths.inventory_path
    if not inv.is_file():
        raise FileNotFoundError(f"Inventory not found at {inv}. Run 'at5-forge init' first.")
    return load_inventory(inv)


def _run_inventory_query(args: dict[str, Any]) -> dict[str, Any]:
    doc = _load_inv(args.get("inventory_path"))
    mode = str(args["mode"])
    if mode == "summary":
        return inventory_summary(doc)
    if mode == "search":
        cat = cast(GearCategory | None, args.get("category"))
        results = inventory_search(
            doc,
            category=cat,
            query=args.get("query"),
            licensed_only=bool(args.get("licensed_only", False)),
            limit=int(args.get("limit", 15)),
        )
        return {"results": results, "count": len(results)}
    if mode == "inspect":
        slug = args.get("slug")
        if not slug:
            raise ValueError("'slug' is required when mode='inspect'")
        return inventory_inspect(doc, str(slug))
    raise ValueError(f"Unsupported inventory mode: {mode!r}")


def _run_validate(args: dict[str, Any]) -> dict[str, Any]:
    target = Path(str(args["path"]))
    if not target.is_file():
        raise FileNotFoundError(f"File not found: {target}")
    is_targets = bool(args.get("is_targets", False)) or "targets" in target.name.lower()
    if is_targets:
        spec = load_targets_yaml(target)
        return {"ok": True, "kind": "targets", "preset_class": spec.preset_class, "pickup_class": spec.pickup_class}
    bp = load_blueprint_yaml(target)
    inv = None if args.get("schema_only", False) else _load_inv(args.get("inventory_path"))
    return validate_blueprint(bp, inv, allow_unlicensed=bool(args.get("allow_unlicensed", False))).model_dump()


def _run_compile_or_install(args: dict[str, Any]) -> dict[str, Any]:
    bp = load_blueprint_yaml(Path(str(args["blueprint_path"])))
    inv = _load_inv(args.get("inventory_path"))
    allow_unlicensed = bool(args.get("allow_unlicensed", False))
    if args.get("install", False):
        paths = resolve_paths()
        xml_text = compile_blueprint_to_xml(bp, inv, allow_unlicensed=allow_unlicensed)
        sub = str(args.get("subfolder", "at5-preset-forge")).strip("/\\") or "at5-preset-forge"
        dest = Path(str(args["out_path"])) if args.get("out_path") else (paths.presets_dir / sub / f"{bp.meta.name}.at5p")
        db_p = None if args.get("no_db", False) else (Path(str(args["db_path"])) if args.get("db_path") else paths.presets_db_path)
        res = install_preset_to_amplitube(xml_text, dest, presets_db_path=db_p)
        return {
            "ok": True,
            "installed": True,
            "preset_path": str(res.preset_path),
            "db_path": str(res.db_path) if res.db_path is not None else None,
            "db_updated": res.db_updated,
            "warning": res.warning,
        }
    out_raw = args.get("out_path")
    if not out_raw:
        raise ValueError("'out_path' is required when install=false")
    written = compile_blueprint_to_file(bp, inv, Path(str(out_raw)), allow_unlicensed=allow_unlicensed)
    return {"ok": True, "installed": False, "out_path": str(written), "schema_version": "2"}


def _run_auto_test(args: dict[str, Any]) -> dict[str, Any]:
    paths = resolve_paths()
    inv = _load_inv(args.get("inventory_path"))
    bp_path, targets, out_dir, log_path = _resolve_workspace_files(
        Path(str(args["target_path"])),
        args.get("targets_path"),
        args.get("out_dir"),
    )
    bp = load_blueprint_yaml(bp_path)
    use_mock = bool(args.get("mock", False))
    prefer_local = not use_mock
    di_source = _describe_di_source(args.get("di_path"), prefer_local_di=prefer_local)
    di_audio, di_sr, di_segs, trim_db = _load_di_for_run(
        args.get("di_path"), args.get("manifest_path"), targets, prefer_local_di=prefer_local
    )
    ref_prof = profile_reference_file(Path(str(args["ref_path"])), tuning_root_hz=targets.tuning_root_hz) if args.get("ref_path") else None

    state_dir = Path(str(args["state_dir"])) if args.get("state_dir") else paths.daemon_state_dir
    ephemeral: DaemonServer | None = None
    if (state_dir / "daemon.json").is_file() and not use_mock and not args.get("vst3_path"):
        client = DaemonClient.from_state_dir(state_dir)
    else:
        vst3 = Path(str(args["vst3_path"])) if args.get("vst3_path") else paths.vst3_path
        ephemeral = DaemonServer(backend="mock" if use_mock else "vst3", vst3_path=None if use_mock else vst3, state_dir=None)
        ephemeral.start()
        client = ephemeral.client()
    try:
        calibrate = bool(args.get("calibrate", False))
        res = run_calibration_pipeline(
            bp, targets, inv, client,
            di_audio=di_audio, di_sr=di_sr, di_segments=di_segs, out_dir=out_dir,
            calibrate=calibrate, allow_unlicensed=bool(args.get("allow_unlicensed", False)),
            ref_profile=ref_prof,
            write_blueprint_path=bp_path if args.get("write_blueprint", False) else None,
            calibration_log_path=log_path if calibrate else None,
        )
    finally:
        if ephemeral is not None:
            ephemeral.stop()

    return {
        "ok": res.passed,
        "preset_name": res.preset_name,
        "di_source": di_source,
        "di_anchor_trim_db": trim_db,
        "hard_failures": res.hard_failures,
        "warnings": res.warnings,
        "loss_initial": res.loss_initial,
        "loss_final": res.loss_final,
        "report_json": res.report_json_path,
        "report_md": res.report_md_path,
        "plots_png": res.plots_png_path,
        "best_yaml": res.best_yaml_path,
        "stages": [s.model_dump() for s in res.stages],
        "reference_comparison": res.reference_comparison,
    }


def dispatch_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Execute one named MCP tool synchronously and return structured dict result."""
    if name == "at5_inventory_query":
        return _run_inventory_query(arguments)
    if name == "at5_new_preset":
        written = scaffold_preset_workspace(Path(str(arguments["dest_dir"])), str(arguments["name"]))
        return {"ok": True, "files": [str(p) for p in written]}
    if name == "at5_validate":
        return _run_validate(arguments)
    if name == "at5_compile_or_install":
        return _run_compile_or_install(arguments)
    if name == "at5_profile_reference":
        prof = profile_reference_file(Path(str(arguments["audio_path"])), tuning_root_hz=float(arguments.get("tuning_root_hz", 82.41)))
        if arguments.get("out_json_path"):
            out_p = Path(str(arguments["out_json_path"]))
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(prof.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n")
        return prof.model_dump()
    if name == "at5_auto_test":
        return _run_auto_test(arguments)
    raise ValueError(f"Unknown MCP tool: {name!r}")
