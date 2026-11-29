"""Command-line entrypoint for at5-preset-forge."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence

from at5_forge import __version__
from at5_forge.paths import resolve_paths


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
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning process exit code."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.command == "info":
        paths = resolve_paths()
        payload = {"version": __version__, "paths": paths.to_dict()}
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print(f"at5-forge {__version__}")
            for key, val in paths.to_dict().items():
                print(f"  {key}: {val}")
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
