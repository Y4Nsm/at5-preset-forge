"""CLI handlers for profile-ref (advisory stem profiling) and auto-test / calibration."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from at5_forge.calibrate.runner import run_calibration_pipeline
from at5_forge.dsp.di_loader import (
    DIManifest,
    DISegment,
    anchor_di_by_pickup,
    load_di_manifest,
    validate_user_di,
)
from at5_forge.dsp.probes import generate_synthetic_di_suite
from at5_forge.dsp.profile_ref import profile_reference_file
from at5_forge.inventory.models import load_inventory
from at5_forge.ir.blueprint import load_blueprint_yaml
from at5_forge.ir.targets import TargetsSpec, load_targets_yaml
from at5_forge.paths import resolve_paths
from at5_forge.vst3.daemon import DaemonClient, DaemonServer


def handle_profile_ref(args: argparse.Namespace) -> int:
    """Analyze a reference guitar stem WAV/FLAC and emit advisory Spectral/LSD profile."""
    in_path = Path(args.audio)
    if not in_path.is_file():
        msg = f"Audio file not found: {in_path}"
        print(json.dumps({"ok": False, "error": msg}) if args.json else msg)
        return 1

    profile = profile_reference_file(in_path, tuning_root_hz=float(args.tuning_hz))
    payload = profile.model_dump_json(indent=2)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload + "\n", encoding="utf-8", newline="\n")

    if args.json:
        print(payload)
    else:
        print(
            f"Reference Profile (advisory_only={profile.advisory_only}): "
            f"double_tracked={profile.double_tracked_detected} (rho_LR={profile.rho_lr})"
        )
        for alert in profile.alerts:
            print(f"  ALERT: {alert}")
    return 0


def _resolve_workspace_files(
    target_path: Path,
    targets_override: str | None,
    out_dir_override: str | None,
) -> tuple[Path, TargetsSpec, Path, Path | None]:
    if target_path.is_dir():
        bp_path = target_path / "03-at5-blueprint.yaml"
        t_path = Path(targets_override) if targets_override else (target_path / "02-spec-targets.yaml")
        out_dir = Path(out_dir_override) if out_dir_override else target_path
        log_path: Path | None = target_path / "04-calibration-log.md"
    else:
        bp_path = target_path
        default_t = target_path.parent / "02-spec-targets.yaml"
        t_path = Path(targets_override) if targets_override else default_t
        out_dir = Path(out_dir_override) if out_dir_override else target_path.parent
        log_path = None
    targets = load_targets_yaml(t_path) if t_path.is_file() else TargetsSpec()
    return bp_path, targets, out_dir, log_path


def _load_di_for_run(
    di_override: str | None,
    manifest_override: str | None,
    targets: TargetsSpec,
) -> tuple[np.ndarray, int, dict[str, tuple[float, float]], float]:
    if not di_override:
        raw_di, segments = generate_synthetic_di_suite(sr=48000, tuning_root_hz=targets.tuning_root_hz)
        fallback_manifest = DIManifest(
            sample_rate=48000,
            pickup_class=targets.pickup_class,
            tuning_root_hz=targets.tuning_root_hz,
            segments=[DISegment(name=k, start_s=v[0], end_s=v[1]) for k, v in segments.items()],
        )
        anchored, trim_db = anchor_di_by_pickup(raw_di, 48000, fallback_manifest, pickup_class=targets.pickup_class)
        return anchored, 48000, segments, trim_db

    di_path = Path(di_override)
    data_nf, sr = sf.read(str(di_path), dtype="float32", always_2d=True)
    mono: np.ndarray = np.asarray(
        np.mean(data_nf, axis=1, dtype=np.float64) if data_nf.shape[1] > 1 else data_nf[:, 0],
        dtype=np.float64,
    )
    dur_s = len(mono) / sr
    if manifest_override:
        manifest = load_di_manifest(Path(manifest_override))
        _ = validate_user_di(mono, int(sr), manifest)
    else:
        manifest = DIManifest(
            sample_rate=int(sr),
            pickup_class=targets.pickup_class,
            tuning_root_hz=targets.tuning_root_hz,
            anchor_segment="power_chord_sustain",
            segments=[
                DISegment(name="silence_pre", start_s=0.0, end_s=min(1.5, 0.08 * dur_s)),
                DISegment(name="chug_isolated", start_s=min(1.5, 0.08 * dur_s), end_s=min(5.0, 0.30 * dur_s)),
                DISegment(name="power_chord_sustain", start_s=min(5.0, 0.30 * dur_s), end_s=min(7.5, 0.50 * dur_s)),
                DISegment(name="lead_sustain_decay", start_s=min(7.5, 0.50 * dur_s), end_s=min(11.0, 0.75 * dur_s)),
                DISegment(name="dynamic_touch", start_s=min(11.0, 0.75 * dur_s), end_s=dur_s),
            ],
        )
    anchored, trim_db = anchor_di_by_pickup(mono, int(sr), manifest, pickup_class=targets.pickup_class)
    return anchored, int(sr), manifest.segment_map(), trim_db


def handle_auto_test(args: argparse.Namespace) -> int:
    """Run DSP auto-test and optional Dry-Core -> Wet-Rig calibration via daemon."""
    paths = resolve_paths()
    inv_path = Path(args.inventory) if args.inventory else paths.inventory_path
    if not inv_path.is_file():
        msg = f"Inventory not found at {inv_path}. Run 'at5-forge init' first."
        print(json.dumps({"ok": False, "error": msg}) if args.json else msg)
        return 1

    target = Path(args.target)
    if not target.exists():
        msg = f"Target path not found: {target}"
        print(json.dumps({"ok": False, "error": msg}) if args.json else msg)
        return 1

    bp_path, targets, out_dir, log_path = _resolve_workspace_files(target, args.targets, args.out_dir)
    blueprint = load_blueprint_yaml(bp_path)
    inventory = load_inventory(inv_path)
    di_audio, di_sr, di_segments, trim_db = _load_di_for_run(args.di, args.manifest, targets)
    ref_prof = profile_reference_file(Path(args.ref), tuning_root_hz=targets.tuning_root_hz) if args.ref else None

    state_dir = Path(args.state_dir) if args.state_dir else paths.daemon_state_dir
    ephemeral_srv: DaemonServer | None = None
    if (state_dir / "daemon.json").is_file() and not args.mock and not args.vst3:
        client = DaemonClient.from_state_dir(state_dir)
    else:
        backend = "mock" if args.mock else "vst3"
        vst3_path = Path(args.vst3) if args.vst3 else paths.vst3_path
        ephemeral_srv = DaemonServer(
            backend=backend,
            vst3_path=None if backend == "mock" else vst3_path,
            max_reloads=50,
            state_dir=None,
        )
        ephemeral_srv.start()
        client = ephemeral_srv.client()

    try:
        res = run_calibration_pipeline(
            blueprint,
            targets,
            inventory,
            client,
            di_audio=di_audio,
            di_sr=di_sr,
            di_segments=di_segments,
            out_dir=out_dir,
            calibrate=bool(args.calibrate),
            allow_unlicensed=bool(args.allow_unlicensed),
            ref_profile=ref_prof,
            write_blueprint_path=bp_path if args.write_blueprint else None,
            calibration_log_path=log_path if args.calibrate else None,
        )
    finally:
        if ephemeral_srv is not None:
            ephemeral_srv.stop()

    out_summary: dict[str, Any] = {
        "ok": res.passed,
        "preset_name": res.preset_name,
        "calibrated": res.calibrated,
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
    if args.json:
        print(json.dumps(out_summary, indent=2))
    else:
        status = "PASS" if res.passed else "FAIL"
        print(
            f"auto-test {status}: {res.preset_name} "
            f"(hard_failures={res.hard_failures}, warnings={res.warnings}, "
            f"loss {res.loss_initial:.3f} -> {res.loss_final:.3f})"
        )
        print(f"  Report: {res.report_md_path}")
    return 0 if res.passed else 1
