"""MCP tool dispatcher for the 11 progressive at5-preset-forge tools."""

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
from at5_forge.ir.targets import PickupClass, PresetClass, load_targets_yaml
from at5_forge.ir.validator import validate_blueprint
from at5_forge.mcp.extra_tools import (
    run_daemon_control,
    run_job_status,
    run_probe_auth,
    run_render_preview,
    run_verify_install,
)
from at5_forge.mcp.jobs import DEFAULT_JOB_MANAGER
from at5_forge.mcp.schemas import TOOL_DEFINITIONS
from at5_forge.paths import resolve_paths
from at5_forge.templates import scaffold_preset_workspace
from at5_forge.vst3.connection import connect_or_spawn_daemon, verify_cold_vst3_boot
from at5_forge.vst3.db_sync import install_preset_to_amplitube

__all__ = ["TOOL_DEFINITIONS", "dispatch_tool"]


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
        prev_bytes = dest.read_bytes() if dest.is_file() else None
        res = install_preset_to_amplitube(xml_text, dest, presets_db_path=db_p)
        boot_health: dict[str, Any] | None = None
        if bool(args.get("verify_boot", False)):
            vst3 = Path(str(args["vst3_path"])) if args.get("vst3_path") else paths.vst3_path
            try:
                boot_health = verify_cold_vst3_boot(vst3, use_mock=bool(args.get("mock", False)))
            except Exception as exc:
                if prev_bytes is not None:
                    dest.write_bytes(prev_bytes)
                else:
                    dest.unlink(missing_ok=True)
                raise RuntimeError(f"Cold VST3 boot verification failed (rolled back {dest.name}): {exc}") from exc
        return {
            "ok": True,
            "installed": True,
            "preset_path": str(res.preset_path),
            "db_path": str(res.db_path) if res.db_path is not None else None,
            "db_updated": res.db_updated,
            "warning": res.warning,
            **({"boot_health": boot_health} if boot_health is not None else {}),
        }
    out_raw = args.get("out_path")
    if not out_raw:
        raise ValueError("'out_path' is required when install=false")
    written = compile_blueprint_to_file(bp, inv, Path(str(out_raw)), allow_unlicensed=allow_unlicensed)
    return {"ok": True, "installed": False, "out_path": str(written), "schema_version": "2"}


def _execute_auto_test(args: dict[str, Any]) -> dict[str, Any]:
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
    vst3_override = Path(str(args["vst3_path"])) if args.get("vst3_path") else None
    client, ephemeral = connect_or_spawn_daemon(
        state_dir=state_dir,
        use_mock=use_mock,
        vst3_override=vst3_override,
        default_vst3_path=paths.vst3_path,
        max_reloads=25,
    )
    try:
        res = run_calibration_pipeline(
            bp, targets, inv, client,
            di_audio=di_audio, di_sr=di_sr, di_segments=di_segs, out_dir=out_dir,
            calibrate=bool(args.get("calibrate", False)),
            allow_unlicensed=bool(args.get("allow_unlicensed", False)),
            ref_profile=ref_prof,
            guide_by_ref=bool(args.get("guide_by_ref", False)),
            write_blueprint_path=bp_path if args.get("write_blueprint", False) else None,
            calibration_log_path=log_path,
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


def _run_auto_test(args: dict[str, Any]) -> dict[str, Any]:
    if bool(args.get("async_job", False)):
        job_id = DEFAULT_JOB_MANAGER.submit(lambda: _execute_auto_test(dict(args)))
        return {"ok": True, "async": True, "job_id": job_id, "status": "running"}
    return _execute_auto_test(args)


def dispatch_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Execute one named MCP tool synchronously (or launch async_job) and return dict result."""
    if name == "at5_inventory_query":
        return _run_inventory_query(arguments)
    if name == "at5_new_preset":
        p_cls = cast(PresetClass | None, arguments.get("preset_class"))
        k_cls = cast(PickupClass | None, arguments.get("pickup_class"))
        written = scaffold_preset_workspace(
            Path(str(arguments["dest_dir"])), str(arguments["name"]), preset_class=p_cls, pickup_class=k_cls
        )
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
    if name == "at5_job_status":
        return run_job_status(arguments)
    if name == "at5_probe_auth":
        return run_probe_auth(arguments)
    if name == "at5_render_preview":
        return run_render_preview(arguments)
    if name == "at5_daemon_control":
        return run_daemon_control(arguments)
    if name == "at5_verify_install":
        return run_verify_install(arguments)
    raise ValueError(f"Unknown MCP tool: {name!r}")
