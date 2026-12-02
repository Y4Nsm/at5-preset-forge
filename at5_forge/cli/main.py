"""Command-line entrypoint for at5-preset-forge."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from at5_forge import __version__
from at5_forge.cli.calibrate_cmds import handle_auto_test, handle_profile_ref
from at5_forge.cli.commands import (
    handle_compile,
    handle_info,
    handle_init,
    handle_inventory,
    handle_new_preset,
    handle_validate,
)
from at5_forge.cli.daemon_cmds import handle_daemon, handle_install


def build_parser() -> argparse.ArgumentParser:
    """Build top-level argument parser for at5-forge."""
    parser = argparse.ArgumentParser(
        prog="at5-forge",
        description="Deterministic YAML-to-.at5p preset compiler, VST3 state codec, and DSP testbench for AmpliTube 5.",
    )
    parser.add_argument("--version", action="version", version=f"at5-forge {__version__}")

    sub = parser.add_subparsers(dest="command")

    info_cmd = sub.add_parser("info", help="Print package version and resolved local paths.")
    info_cmd.add_argument("--json", action="store_true", help="Emit machine-readable JSON output.")

    init_cmd = sub.add_parser("init", help="Build local inventory.json from .at5p corpus and optional .pak.")
    init_cmd.add_argument("--no-pak", action="store_true", help="Disable reading local AmpliTube 5.pak metadata.")
    init_cmd.add_argument("--output", help="Override output inventory.json path.")
    init_cmd.add_argument("--probe-auth", action="store_true", help="Probe gear authorization via isolated canary.")
    init_cmd.add_argument("--probe-category", help="Restrict --probe-auth to one gear category.")
    init_cmd.add_argument("--probe-slugs", help="Comma-separated slugs to probe with --probe-auth.")
    init_cmd.add_argument("--probe-limit", type=int, help="Max items to probe with --probe-auth.")
    init_cmd.add_argument("--mock", action="store_true", help="Use MockPluginEngine during --probe-auth.")
    init_cmd.add_argument("--vst3", help="Override AmpliTube 5.vst3 path during --probe-auth.")
    init_cmd.add_argument("--state-dir", help="Reuse running daemon state directory during --probe-auth.")
    init_cmd.add_argument("--fetch-di", action="store_true", help="Download MIT guitar DI suite (TONE3000) with SHA-256 verification.")
    init_cmd.add_argument("--di-url", help="Override real guitar DI suite archive/WAV URL.")
    init_cmd.add_argument("--di-sha256", help="Expected SHA-256 hex digest for --fetch-di.")
    init_cmd.add_argument("--di-dir", help="Destination directory for --fetch-di.")
    init_cmd.add_argument("--json", action="store_true", help="Emit JSON output.")

    inv_cmd = sub.add_parser("inventory", help="Query local gear inventory progressively.")
    inv_sub = inv_cmd.add_subparsers(dest="inv_command", required=True)

    inv_sum = inv_sub.add_parser("summary", help="Show category and authorization totals (<500B).")
    inv_sum.add_argument("--inventory", help="Override inventory.json path.")
    inv_sum.add_argument("--json", action="store_true", help="Emit JSON output.")

    inv_search = inv_sub.add_parser("search", help="Search gear slugs without parameter dumps.")
    inv_search.add_argument("--category", help="Filter by gear category.")
    inv_search.add_argument("--query", help="Case-insensitive regex filter.")
    inv_search.add_argument("--licensed-only", action="store_true", help="Restrict to authorized=true items.")
    inv_search.add_argument("--limit", type=int, default=15, help="Max results (default 15).")
    inv_search.add_argument("--inventory", help="Override inventory.json path.")
    inv_search.add_argument("--json", action="store_true", help="Emit JSON output.")

    inv_insp = inv_sub.add_parser("inspect", help="Inspect exact parameter schema of a single slug.")
    inv_insp.add_argument("slug", help="Canonical gear slug.")
    inv_insp.add_argument("--inventory", help="Override inventory.json path.")
    inv_insp.add_argument("--json", action="store_true", help="Emit JSON output.")

    new_cmd = sub.add_parser("new-preset", help="Scaffold a new preset engineering workspace.")
    new_cmd.add_argument("dest_dir", help="Destination directory for preset workspace files.")
    new_cmd.add_argument("--name", required=True, help="Preset name.")
    new_cmd.add_argument("--preset-class", choices=("clean", "crunch", "high_gain", "lead"), help="Optional target preset class.")
    new_cmd.add_argument(
        "--pickup-class",
        choices=("single_coil_vintage", "humbucker_paf", "humbucker_high_output", "active_emg"),
        help="Optional guitar pickup class.",
    )
    new_cmd.add_argument("--json", action="store_true", help="Emit JSON output.")

    val_cmd = sub.add_parser("validate", help="Validate blueprint or targets YAML.")
    val_cmd.add_argument("path", help="Path to 03-at5-blueprint.yaml or 02-spec-targets.yaml.")
    val_cmd.add_argument("--schema-only", action="store_true", help="Validate YAML schema without inventory lookup.")
    val_cmd.add_argument("--targets", action="store_true", help="Force validation as 02-spec-targets.yaml.")
    val_cmd.add_argument("--inventory", help="Override inventory.json path.")
    val_cmd.add_argument("--allow-unlicensed", action="store_true", help="Allow authorized=false items.")
    val_cmd.add_argument("--json", action="store_true", help="Emit JSON output.")

    comp_cmd = sub.add_parser("compile", help="Compile a blueprint YAML into a Version='2' .at5p preset.")
    comp_cmd.add_argument("blueprint", help="Path to 03-at5-blueprint.yaml.")
    comp_cmd.add_argument("--out", required=True, help="Output .at5p file path.")
    comp_cmd.add_argument("--inventory", help="Override inventory.json path.")
    comp_cmd.add_argument("--allow-unlicensed", action="store_true", help="Allow authorized=false items.")
    comp_cmd.add_argument("--guid", help="Optional explicit preset GUID.")
    comp_cmd.add_argument("--json", action="store_true", help="Emit JSON output.")

    inst_cmd = sub.add_parser("install", help="Compile blueprint and install to AmpliTube 5 Presets/ + Presets.db.")
    inst_cmd.add_argument("blueprint", help="Path to 03-at5-blueprint.yaml.")
    inst_cmd.add_argument("--out", help="Optional explicit destination .at5p path.")
    inst_cmd.add_argument("--subfolder", default="at5-preset-forge", help="Subfolder inside Presets/ (default at5-preset-forge).")
    inst_cmd.add_argument("--inventory", help="Override inventory.json path.")
    inst_cmd.add_argument("--db", help="Override Presets.db path.")
    inst_cmd.add_argument("--no-db", action="store_true", help="Skip Presets.db registration.")
    inst_cmd.add_argument("--verify-boot", action="store_true", help="Run cold VST3 boot check after writing and rollback on crash.")
    inst_cmd.add_argument("--vst3", help="Override AmpliTube 5.vst3 path for --verify-boot.")
    inst_cmd.add_argument("--mock", action="store_true", help="Use MockPluginEngine for --verify-boot.")
    inst_cmd.add_argument("--allow-unlicensed", action="store_true", help="Allow authorized=false items.")
    inst_cmd.add_argument("--json", action="store_true", help="Emit JSON output.")

    dae_cmd = sub.add_parser("daemon", help="Manage isolated localhost VST3/mock render daemon.")
    dae_sub = dae_cmd.add_subparsers(dest="daemon_command", required=True)
    dae_start = dae_sub.add_parser("start", help="Start isolated render daemon.")
    dae_start.add_argument("--mock", action="store_true", help="Run with MockPluginEngine.")
    dae_start.add_argument("--vst3", help="Override AmpliTube 5.vst3 path.")
    dae_start.add_argument("--port", type=int, default=0, help="HTTP port (default ephemeral).")
    dae_start.add_argument("--max-reloads", type=int, default=25, help="Recycle worker every N reloads.")
    dae_start.add_argument("--state-dir", help="Override daemon state directory.")
    dae_start.add_argument("--json", action="store_true", help="Emit JSON output.")

    dae_stat = dae_sub.add_parser("status", help="Check running daemon health.")
    dae_stat.add_argument("--state-dir", help="Override daemon state directory.")
    dae_stat.add_argument("--json", action="store_true", help="Emit JSON output.")

    dae_stop = dae_sub.add_parser("stop", help="Stop running daemon cleanly.")
    dae_stop.add_argument("--state-dir", help="Override daemon state directory.")
    dae_stop.add_argument("--json", action="store_true", help="Emit JSON output.")

    prof_cmd = sub.add_parser("profile-ref", help="Extract advisory 1/2-oct reference guitar stem profile.")
    prof_cmd.add_argument("audio", help="Path to reference guitar WAV/FLAC stem.")
    prof_cmd.add_argument("--out", help="Optional output JSON path.")
    prof_cmd.add_argument("--tuning-hz", type=float, default=82.41, help="Tuning root Hz (default 82.41).")
    prof_cmd.add_argument("--json", action="store_true", help="Emit JSON output.")

    auto_cmd = sub.add_parser("auto-test", help="Run DSP testbench and optional Dry-Core/Wet-Rig calibration.")
    auto_cmd.add_argument("target", help="Preset workspace dir or 03-at5-blueprint.yaml path.")
    auto_cmd.add_argument("--targets", help="Override 02-spec-targets.yaml path.")
    auto_cmd.add_argument("--di", help="Optional user DI WAV path (default procedural synthetic suite).")
    auto_cmd.add_argument("--manifest", help="Optional DI manifest JSON when passing --di.")
    auto_cmd.add_argument("--ref", help="Optional reference stem WAV/FLAC for advisory comparison.")
    auto_cmd.add_argument("--guide-by-ref", action="store_true", help="Include bleed-masked 150Hz-6kHz reference LSD in calibration loss.")
    auto_cmd.add_argument("--inventory", help="Override inventory.json path.")
    auto_cmd.add_argument("--mock", action="store_true", help="Run against MockPluginEngine.")
    auto_cmd.add_argument("--vst3", help="Override AmpliTube 5.vst3 path.")
    auto_cmd.add_argument("--state-dir", help="Reuse running daemon state directory if active.")
    auto_cmd.add_argument("--calibrate", action="store_true", help="Run Stages 1-3 automated calibration.")
    auto_cmd.add_argument("--write-blueprint", action="store_true", help="Write calibrated blueprint back to YAML.")
    auto_cmd.add_argument("--allow-unlicensed", action="store_true", help="Allow authorized=false items.")
    auto_cmd.add_argument("--out-dir", help="Override output directory for reports and plots.")
    auto_cmd.add_argument("--json", action="store_true", help="Emit JSON output.")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning process exit code."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    handlers = {
        "info": handle_info,
        "init": handle_init,
        "inventory": handle_inventory,
        "new-preset": handle_new_preset,
        "validate": handle_validate,
        "compile": handle_compile,
        "install": handle_install,
        "daemon": handle_daemon,
        "profile-ref": handle_profile_ref,
        "auto-test": handle_auto_test,
    }
    handler = handlers.get(args.command)
    if handler is not None:
        return handler(args)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
