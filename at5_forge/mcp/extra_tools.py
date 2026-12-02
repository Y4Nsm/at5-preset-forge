"""Handlers for async job polling, auth probing, preview WAV rendering, daemon control, and install verification."""

from __future__ import annotations

import difflib
import sqlite3
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, cast

import numpy as np
import soundfile as sf

from at5_forge.cli.calibrate_cmds import _load_di_for_run
from at5_forge.compiler.compile_at5p import compile_blueprint_to_xml
from at5_forge.dsp.di_loader import align_rendered_audio
from at5_forge.dsp.evaluator import extract_segment
from at5_forge.dsp.metrics import (
    compute_8_band_parseval,
    compute_mono_correlation,
    compute_true_peak_dbtp,
)
from at5_forge.dsp.reports import evaluate_targets
from at5_forge.inventory.models import GearCategory, load_inventory, save_inventory_atomic
from at5_forge.inventory.probe_auth import probe_inventory_authorization
from at5_forge.ir.blueprint import load_blueprint_yaml
from at5_forge.ir.targets import TargetsSpec, load_targets_yaml
from at5_forge.mcp.jobs import DEFAULT_JOB_MANAGER
from at5_forge.paths import resolve_paths
from at5_forge.vst3.connection import connect_or_spawn_daemon, verify_cold_vst3_boot
from at5_forge.vst3.daemon import DaemonClient, DaemonServer

_MANAGED_DAEMONS: dict[str, DaemonServer] = {}


def run_job_status(args: dict[str, Any]) -> dict[str, Any]:
    return DEFAULT_JOB_MANAGER.get(str(args["job_id"]))


def run_probe_auth(args: dict[str, Any]) -> dict[str, Any]:
    paths = resolve_paths()
    inv_path = Path(str(args["inventory_path"])) if args.get("inventory_path") else paths.inventory_path
    if not inv_path.is_file():
        raise FileNotFoundError(f"Inventory not found at {inv_path}. Run 'at5-forge init' first.")
    doc = load_inventory(inv_path)
    state_dir = Path(str(args["state_dir"])) if args.get("state_dir") else paths.daemon_state_dir
    use_mock = bool(args.get("mock", False))
    vst3_override = Path(str(args["vst3_path"])) if args.get("vst3_path") else None
    client, ephemeral = connect_or_spawn_daemon(
        state_dir=state_dir, use_mock=use_mock, vst3_override=vst3_override, default_vst3_path=paths.vst3_path
    )
    try:
        cat_raw = args.get("category")
        cats: tuple[GearCategory, ...] = (
            (cast(GearCategory, str(cat_raw)),) if cat_raw else ("amp", "stomp", "cab", "rack", "loop_fx")
        )
        raw_slugs = args.get("slugs")
        slugs = [str(s) for s in raw_slugs] if isinstance(raw_slugs, list) else None
        stats = probe_inventory_authorization(
            doc,
            client,
            categories=cats,
            slugs=slugs,
            limit=int(args["limit"]) if args.get("limit") is not None else None,
            merge_reflected_params=bool(args.get("merge_reflected_params", True)),
        )
    finally:
        if ephemeral is not None:
            ephemeral.stop()
    save_inventory_atomic(inv_path, doc)
    return {"ok": True, "inventory_path": str(inv_path), **stats}


def run_render_preview(args: dict[str, Any]) -> dict[str, Any]:
    paths = resolve_paths()
    if args.get("at5p_path"):
        at5p_p = Path(str(args["at5p_path"]))
        if not at5p_p.is_file():
            raise FileNotFoundError(f"Preset file not found: {at5p_p}")
        xml_text = at5p_p.read_text(encoding="utf-8")
        preset_name = at5p_p.stem
    elif args.get("blueprint_path"):
        bp_p = Path(str(args["blueprint_path"]))
        inv_path = Path(str(args["inventory_path"])) if args.get("inventory_path") else paths.inventory_path
        bp = load_blueprint_yaml(bp_p)
        xml_text = compile_blueprint_to_xml(bp, load_inventory(inv_path), allow_unlicensed=bool(args.get("allow_unlicensed", False)))
        preset_name = bp.meta.name
    else:
        raise ValueError("Provide either 'blueprint_path' or 'at5p_path'")

    targets = TargetsSpec.model_validate({"pickup_class": str(args.get("pickup_class", "humbucker_paf"))})
    use_mock = bool(args.get("mock", False))
    di_audio, di_sr, _, _ = _load_di_for_run(args.get("di_path"), None, targets, prefer_local_di=not use_mock)

    state_dir = Path(str(args["state_dir"])) if args.get("state_dir") else paths.daemon_state_dir
    vst3_override = Path(str(args["vst3_path"])) if args.get("vst3_path") else None
    client, ephemeral = connect_or_spawn_daemon(
        state_dir=state_dir, use_mock=use_mock, vst3_override=vst3_override, default_vst3_path=paths.vst3_path
    )
    try:
        rendered, _ = client.render_array(xml_text, di_audio, di_sr, preset_name=preset_name)
    finally:
        if ephemeral is not None:
            ephemeral.stop()

    out_wav = Path(str(args["out_wav_path"]))
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out_wav), rendered.T, di_sr, subtype="PCM_24")
    rms_db = round(float(20.0 * np.log10(max(float(np.sqrt(np.mean(rendered ** 2))), 1e-12))), 2)
    return {
        "ok": True,
        "out_wav_path": str(out_wav),
        "sample_rate": di_sr,
        "duration_s": round(rendered.shape[-1] / di_sr, 3),
        "true_peak_dbtp": compute_true_peak_dbtp(rendered, di_sr),
        "rms_dbfs": rms_db,
        "mono_correlation": compute_mono_correlation(rendered),
    }


def run_daemon_control(args: dict[str, Any]) -> dict[str, Any]:
    paths = resolve_paths()
    action = str(args["action"])
    state_dir = Path(str(args["state_dir"])) if args.get("state_dir") else paths.daemon_state_dir
    skey = str(state_dir.resolve())

    def _stop() -> bool:
        stopped = False
        srv = _MANAGED_DAEMONS.pop(skey, None)
        if srv is not None:
            srv.stop()
            stopped = True
        if (state_dir / "daemon.json").is_file():
            try:
                DaemonClient.from_state_dir(state_dir, timeout=3.0).shutdown()
                stopped = True
            except Exception:
                (state_dir / "daemon.json").unlink(missing_ok=True)
        return stopped

    if action == "status":
        if (state_dir / "daemon.json").is_file():
            try:
                h = DaemonClient.from_state_dir(state_dir, timeout=3.0).health()
                return {"ok": True, "running": True, **h}
            except Exception:
                pass
        return {"ok": True, "running": False}
    if action == "stop":
        return {"ok": True, "running": False, "stopped": _stop()}
    if action in ("start", "restart"):
        if action == "restart":
            _stop()
        elif (state_dir / "daemon.json").is_file():
            try:
                h = DaemonClient.from_state_dir(state_dir, timeout=3.0).health()
                return {"ok": True, "running": True, "already_running": True, **h}
            except Exception:
                _stop()
        use_mock = bool(args.get("mock", False))
        vst3 = Path(str(args["vst3_path"])) if args.get("vst3_path") else paths.vst3_path
        srv = DaemonServer(
            backend="mock" if use_mock else "vst3",
            vst3_path=None if use_mock else vst3,
            max_reloads=int(args.get("max_reloads", 25)),
            state_dir=state_dir,
        )
        info = srv.start()
        _MANAGED_DAEMONS[skey] = srv
        return {"ok": True, "running": True, "port": info.port, "backend": info.backend, "pid": info.pid}
    raise ValueError(f"Unsupported daemon action: {action!r}")


def run_verify_install(args: dict[str, Any]) -> dict[str, Any]:
    paths = resolve_paths()
    at5p_p = Path(str(args["at5p_path"]))
    if not at5p_p.is_file():
        raise FileNotFoundError(f"Preset file not found: {at5p_p}")
    disk_xml = at5p_p.read_text(encoding="utf-8")
    root = ET.fromstring(disk_xml)
    use_mock = bool(args.get("mock", False))
    vst3_p = Path(str(args["vst3_path"])) if args.get("vst3_path") else paths.vst3_path
    boot_health = verify_cold_vst3_boot(vst3_p, use_mock=use_mock)

    db_info: dict[str, Any] | None = None
    db_p = Path(str(args["db_path"])) if args.get("db_path") else paths.presets_db_path
    if db_p.is_file():
        con = sqlite3.connect(f"file:{db_p}?mode=ro", uri=True)
        try:
            integ = con.execute("PRAGMA integrity_check").fetchone()
            rows = con.execute("SELECT COUNT(*) FROM pXcPresets WHERE OriginalFileName = ?", (str(at5p_p.resolve()),)).fetchone()
            db_info = {"db_path": str(db_p), "integrity": integ[0] if integ else "unknown", "matching_rows": int(rows[0]) if rows else 0}
        finally:
            con.close()

    xml_match: bool | None = None
    diff_preview: list[str] = []
    if args.get("blueprint_path"):
        inv_p = Path(str(args["inventory_path"])) if args.get("inventory_path") else paths.inventory_path
        bp = load_blueprint_yaml(Path(str(args["blueprint_path"])))
        compiled = compile_blueprint_to_xml(bp, load_inventory(inv_p), preset_guid=root.attrib.get("GUID"), allow_unlicensed=True)
        diff = list(difflib.unified_diff(compiled.splitlines(), disk_xml.splitlines(), fromfile="compiled", tofile="on_disk", lineterm=""))
        xml_match = len(diff) == 0
        diff_preview = diff[:25]

    dsp_audit: dict[str, Any] | None = None
    if bool(args.get("run_dsp_audit", False)):
        t_path = Path(str(args["targets_path"])) if args.get("targets_path") else (at5p_p.parent / "02-spec-targets.yaml")
        targets = load_targets_yaml(t_path) if t_path.is_file() else TargetsSpec()
        di_audio, di_sr, di_segs, _ = _load_di_for_run(None, None, targets, prefer_local_di=not use_mock)
        client, eph = connect_or_spawn_daemon(state_dir=paths.daemon_state_dir, use_mock=use_mock, vst3_override=vst3_p)
        try:
            out, meta = client.render_array(disk_xml, di_audio, di_sr, preset_name=at5p_p.stem)
        finally:
            if eph is not None:
                eph.stop()
        aligned, _ = align_rendered_audio(di_audio, out, di_sr, reported_latency_samples=int(meta.get("reported_latency_samples", 7)))
        pc = extract_segment(aligned, di_sr, di_segs["power_chord_sustain"]) if "power_chord_sustain" in di_segs else aligned
        rep = evaluate_targets(
            at5p_p.stem,
            {"bands_db": compute_8_band_parseval(pc, di_sr, tuning_root_hz=targets.tuning_root_hz), "true_peak_dbtp": compute_true_peak_dbtp(aligned, di_sr), "mono_correlation": compute_mono_correlation(aligned)},
            targets,
        )
        dsp_audit = {"passed": rep.passed, "hard_failures": rep.hard_failures, "warnings": rep.warnings}

    return {"ok": True, "at5p_path": str(at5p_p), "version": root.attrib.get("Version"), "boot_health": boot_health, "db": db_info, "xml_match": xml_match, "diff_preview": diff_preview, "dsp_audit": dsp_audit}
