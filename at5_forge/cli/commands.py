"""Subcommand handlers for the at5-forge CLI."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, cast

import yaml
from pydantic import ValidationError

from at5_forge import __version__
from at5_forge.compiler.compile_at5p import CompileError, compile_blueprint_to_file
from at5_forge.dsp.di_fetch import DIFetchError, fetch_di_suite
from at5_forge.inventory.init_cmd import build_inventory
from at5_forge.inventory.models import GearCategory, InventoryDocument, load_inventory, save_inventory_atomic
from at5_forge.inventory.probe_auth import probe_inventory_authorization
from at5_forge.inventory.query import (
    inventory_inspect,
    inventory_search,
    inventory_summary,
)
from at5_forge.ir.blueprint import load_blueprint_yaml
from at5_forge.ir.targets import load_targets_yaml
from at5_forge.ir.validator import validate_blueprint
from at5_forge.paths import ForgePaths, resolve_paths
from at5_forge.templates import scaffold_preset_workspace
from at5_forge.vst3.daemon import DaemonClient, DaemonServer


def _load_inv_or_fail(paths: ForgePaths, inv_override: str | None) -> InventoryDocument:
    inv_path = Path(inv_override) if inv_override else paths.inventory_path
    if not inv_path.is_file():
        raise FileNotFoundError(
            f"Inventory not found at {inv_path}. Run 'at5-forge init' first or pass --inventory."
        )
    return load_inventory(inv_path)


def _emit(payload: Any, *, as_json: bool, plain_text: str, compact_json: bool = False) -> None:
    if as_json:
        if compact_json:
            print(json.dumps(payload, separators=(",", ":")))
        else:
            print(json.dumps(payload, indent=2))
    else:
        print(plain_text)


def handle_info(args: argparse.Namespace) -> int:
    paths = resolve_paths()
    payload = {"version": __version__, "paths": paths.to_dict()}
    lines = [f"at5-forge {__version__}", *(f"  {k}: {v}" for k, v in paths.to_dict().items())]
    _emit(payload, as_json=bool(args.json), plain_text="\n".join(lines))
    return 0


def handle_init(args: argparse.Namespace) -> int:
    paths = resolve_paths()
    out_path = Path(args.output) if args.output else None
    doc, target = build_inventory(paths, no_pak=bool(args.no_pak), output_path=out_path)

    probe_stats: dict[str, int] | None = None
    if bool(getattr(args, "probe_auth", False)):
        state_dir = Path(args.state_dir) if getattr(args, "state_dir", None) else paths.daemon_state_dir
        use_mock = bool(getattr(args, "mock", False))
        vst3_arg = getattr(args, "vst3", None)
        ephemeral: DaemonServer | None = None
        if (state_dir / "daemon.json").is_file() and not use_mock and not vst3_arg:
            client = DaemonClient.from_state_dir(state_dir)
        else:
            backend = "mock" if use_mock else "vst3"
            vst3_path = Path(vst3_arg) if vst3_arg else paths.vst3_path
            ephemeral = DaemonServer(backend=backend, vst3_path=None if use_mock else vst3_path, state_dir=None)
            ephemeral.start()
            client = ephemeral.client()
        try:
            slugs_raw = getattr(args, "probe_slugs", None)
            slugs = [s.strip() for s in slugs_raw.split(",") if s.strip()] if slugs_raw else None
            cat_raw = getattr(args, "probe_category", None)
            cats: tuple[GearCategory, ...] = (
                (cast(GearCategory, cat_raw),) if cat_raw else ("amp", "stomp", "cab", "rack", "loop_fx")
            )
            probe_stats = probe_inventory_authorization(
                doc,
                client,
                categories=cats,
                slugs=slugs,
                limit=getattr(args, "probe_limit", None),
            )
        finally:
            if ephemeral is not None:
                ephemeral.stop()
        save_inventory_atomic(target, doc)

    di_fetch_res: dict[str, Any] | None = None
    if bool(getattr(args, "fetch_di", False)):
        di_dir = Path(args.di_dir) if getattr(args, "di_dir", None) else (paths.data_dir / "di-suite")
        di_url = getattr(args, "di_url", None)
        di_sha = getattr(args, "di_sha256", None)
        manifest_path: Path | None = None
        if di_url is None and di_sha is None:
            for cand in (
                Path.cwd() / "di-suite" / "di-manifest.json",
                Path(__file__).resolve().parents[2] / "di-suite" / "di-manifest.json",
            ):
                if cand.is_file():
                    manifest_path = cand
                    break
        try:
            di_fetch_res = fetch_di_suite(
                di_dir,
                url=di_url,
                manifest_path=manifest_path,
                expected_sha256=di_sha,
            )
        except DIFetchError as exc:
            _emit({"ok": False, "error": str(exc)}, as_json=bool(args.json), plain_text=f"DI fetch failed: {exc}")
            return 1

    summary = inventory_summary(doc)
    payload: dict[str, Any] = {"inventory_path": str(target), "sources": doc.sources, "summary": summary}
    if probe_stats is not None:
        payload["probe_auth"] = probe_stats
    if di_fetch_res is not None:
        payload["di_fetch"] = di_fetch_res
    _emit(
        payload,
        as_json=bool(args.json),
        plain_text=f"Wrote {len(doc.items)} inventory items to {target}",
    )
    return 0


def handle_inventory(args: argparse.Namespace) -> int:
    paths = resolve_paths()
    try:
        doc = _load_inv_or_fail(paths, args.inventory)
    except FileNotFoundError as exc:
        _emit({"error": str(exc)}, as_json=bool(args.json), plain_text=str(exc))
        return 1

    action = args.inv_command
    if action == "summary":
        payload = inventory_summary(doc)
        _emit(payload, as_json=bool(args.json), plain_text=json.dumps(payload, indent=2), compact_json=True)
        return 0

    if action == "search":
        cat = cast(GearCategory | None, args.category)
        results = inventory_search(
            doc,
            category=cat,
            query=args.query,
            licensed_only=bool(args.licensed_only),
            limit=int(args.limit),
        )
        lines = [f"{r['slug']} ({r['category']}) - {r['display_name']} [params={r['param_count']}]" for r in results]
        _emit(
            results,
            as_json=bool(args.json),
            plain_text="\n".join(lines) if lines else "No matching items.",
            compact_json=True,
        )
        return 0

    if action == "inspect":
        try:
            detail = inventory_inspect(doc, args.slug)
        except KeyError as exc:
            _emit({"error": str(exc)}, as_json=bool(args.json), plain_text=str(exc))
            return 1
        _emit(detail, as_json=bool(args.json), plain_text=json.dumps(detail, indent=2))
        return 0

    return 1


def handle_new_preset(args: argparse.Namespace) -> int:
    written = scaffold_preset_workspace(Path(args.dest_dir), args.name)
    payload = {"dest_dir": str(Path(args.dest_dir)), "files": [str(p) for p in written]}
    _emit(
        payload,
        as_json=bool(args.json),
        plain_text="Created preset workspace:\n" + "\n".join(f"  {p}" for p in written),
    )
    return 0


def _is_targets_file(path: Path, force_targets: bool) -> bool:
    if force_targets or "targets" in path.name.lower():
        return True
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    return isinstance(loaded, dict) and "preset_class" in loaded and "rig" not in loaded


def handle_validate(args: argparse.Namespace) -> int:
    target_path = Path(args.path)
    if not target_path.is_file():
        msg = f"File not found: {target_path}"
        _emit({"ok": False, "error": msg}, as_json=bool(args.json), plain_text=msg)
        return 1

    try:
        if _is_targets_file(target_path, bool(args.targets)):
            spec = load_targets_yaml(target_path)
            payload: dict[str, Any] = {
                "ok": True,
                "kind": "targets",
                "preset_class": spec.preset_class,
                "pickup_class": spec.pickup_class,
            }
            _emit(payload, as_json=bool(args.json), plain_text=f"OK (targets: {spec.preset_class}/{spec.pickup_class})")
            return 0

        bp = load_blueprint_yaml(target_path)
    except (ValidationError, yaml.YAMLError, ValueError) as exc:
        err_payload = {"ok": False, "error": str(exc)}
        _emit(err_payload, as_json=bool(args.json), plain_text=f"Validation failed: {exc}")
        return 1

    inventory: InventoryDocument | None = None
    if not args.schema_only:
        try:
            inventory = _load_inv_or_fail(resolve_paths(), args.inventory)
        except FileNotFoundError as exc:
            err_msg = f"{exc} (or pass --schema-only)"
            _emit({"ok": False, "error": err_msg}, as_json=bool(args.json), plain_text=err_msg)
            return 1

    res = validate_blueprint(bp, inventory, allow_unlicensed=bool(args.allow_unlicensed))
    plain_lines = [f"Validation {'PASS' if res.ok else 'FAIL'}: {len(res.errors)} error(s), {len(res.warnings)} warning(s)"]
    for issue in res.errors + res.warnings:
        plain_lines.append(f"  [{issue.severity.upper()}] {issue.path}: {issue.message}")
        if issue.did_you_mean:
            plain_lines.append(f"    did_you_mean: {issue.did_you_mean}")
        if issue.hint:
            plain_lines.append(f"    hint: {issue.hint}")
    _emit(res.model_dump(), as_json=bool(args.json), plain_text="\n".join(plain_lines))
    return 0 if res.ok else 1


def handle_compile(args: argparse.Namespace) -> int:
    bp_path = Path(args.blueprint)
    out_path = Path(args.out)
    try:
        bp = load_blueprint_yaml(bp_path)
        inventory = _load_inv_or_fail(resolve_paths(), args.inventory)
        written = compile_blueprint_to_file(
            bp,
            inventory,
            out_path,
            preset_guid=args.guid,
            allow_unlicensed=bool(args.allow_unlicensed),
        )
    except (FileNotFoundError, ValidationError, yaml.YAMLError, CompileError, ValueError) as exc:
        _emit({"ok": False, "error": str(exc)}, as_json=bool(args.json), plain_text=f"Compile failed: {exc}")
        return 1

    payload = {"ok": True, "out": str(written), "schema_version": "2"}
    _emit(payload, as_json=bool(args.json), plain_text=f"Compiled Version='2' preset to {written}")
    return 0
