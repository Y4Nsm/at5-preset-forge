"""CLI handlers for install (--out / Presets.db sync) and isolated VST3 daemon control."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import yaml
from pydantic import ValidationError

from at5_forge.compiler.compile_at5p import CompileError, compile_blueprint_to_xml
from at5_forge.inventory.models import load_inventory
from at5_forge.ir.blueprint import load_blueprint_yaml
from at5_forge.paths import resolve_paths
from at5_forge.vst3.connection import verify_cold_vst3_boot
from at5_forge.vst3.daemon import DaemonClient, DaemonServer
from at5_forge.vst3.db_sync import install_preset_to_amplitube


def handle_install(args: argparse.Namespace) -> int:
    """Compile blueprint and install .at5p into AmpliTube 5 Presets/ + Presets.db."""
    paths = resolve_paths()
    inv_path = Path(args.inventory) if args.inventory else paths.inventory_path
    if not inv_path.is_file():
        msg = f"Inventory not found at {inv_path}. Run 'at5-forge init' first."
        print(json.dumps({"ok": False, "error": msg}) if args.json else msg)
        return 1

    try:
        bp = load_blueprint_yaml(Path(args.blueprint))
        inventory = load_inventory(inv_path)
        xml_text = compile_blueprint_to_xml(
            bp,
            inventory,
            allow_unlicensed=bool(args.allow_unlicensed),
        )
    except (ValidationError, yaml.YAMLError, CompileError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}) if args.json else f"Install failed: {exc}")
        return 1

    subfolder = args.subfolder.strip("/\\") if args.subfolder else "at5-preset-forge"
    dest_file = Path(args.out) if args.out else (paths.presets_dir / subfolder / f"{bp.meta.name}.at5p")
    db_path = None if args.no_db else (Path(args.db) if args.db else paths.presets_db_path)

    prev_bytes = dest_file.read_bytes() if dest_file.is_file() else None
    res = install_preset_to_amplitube(xml_text, dest_file, presets_db_path=db_path)

    boot_health: dict[str, object] | None = None
    if bool(getattr(args, "verify_boot", False)):
        use_mock = bool(getattr(args, "mock", False))
        vst3_arg = getattr(args, "vst3", None)
        vst3_path = Path(vst3_arg) if vst3_arg else paths.vst3_path
        try:
            boot_health = verify_cold_vst3_boot(vst3_path, use_mock=use_mock)
        except Exception as exc:
            if prev_bytes is not None:
                dest_file.write_bytes(prev_bytes)
            else:
                dest_file.unlink(missing_ok=True)
            err_msg = f"Cold VST3 boot verification failed (rolled back {dest_file.name}): {exc}"
            print(json.dumps({"ok": False, "error": err_msg, "rolled_back": True}) if args.json else err_msg)
            return 1

    payload = {
        "ok": True,
        "preset_path": str(res.preset_path),
        "db_path": str(res.db_path) if res.db_path is not None else None,
        "db_updated": res.db_updated,
        "warning": res.warning,
        **({"boot_health": boot_health} if boot_health is not None else {}),
    }
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"Installed {res.preset_path} (db_updated={res.db_updated})")
        if res.warning:
            print(f"WARNING: {res.warning}")
    return 0


def handle_daemon(args: argparse.Namespace) -> int:
    """Manage the isolated localhost VST3/mock daemon server."""
    paths = resolve_paths()
    state_dir = Path(args.state_dir) if args.state_dir else paths.daemon_state_dir
    action = args.daemon_command

    if action == "status":
        try:
            client = DaemonClient.from_state_dir(state_dir)
            health = client.health()
            print(json.dumps({"running": True, **health}, indent=2) if args.json else f"Daemon running: {health}")
            return 0
        except Exception as exc:
            print(json.dumps({"running": False, "error": str(exc)}) if args.json else f"Daemon not running: {exc}")
            return 1

    if action == "stop":
        try:
            client = DaemonClient.from_state_dir(state_dir)
            res = client.shutdown()
            print(json.dumps(res, indent=2) if args.json else "Daemon stopped.")
            return 0
        except Exception as exc:
            print(json.dumps({"ok": False, "error": str(exc)}) if args.json else f"Daemon stop failed: {exc}")
            return 1

    if action == "start":
        backend = "mock" if args.mock else "vst3"
        vst3_path = Path(args.vst3) if args.vst3 else paths.vst3_path
        srv = DaemonServer(
            backend=backend,
            vst3_path=None if backend == "mock" else vst3_path,
            port=int(args.port),
            max_reloads=int(args.max_reloads),
            state_dir=state_dir,
        )
        info = srv.start()
        print(
            json.dumps({"ok": True, "port": info.port, "backend": info.backend, "pid": info.pid})
            if args.json
            else f"Daemon listening on 127.0.0.1:{info.port} (backend={info.backend})",
            flush=True,
        )
        try:
            while (state_dir / "daemon.json").exists():
                time.sleep(0.2)
        except KeyboardInterrupt:
            pass
        finally:
            srv.stop()
        return 0

    return 1
