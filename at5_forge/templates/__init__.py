"""Packaged preset workspace templates using importlib.resources."""

from __future__ import annotations

from importlib import resources
from pathlib import Path

_TEMPLATE_FILES: tuple[str, ...] = (
    "00-session-log.md",
    "01-research.md",
    "02-spec-targets.yaml",
    "03-at5-blueprint.yaml",
    "04-calibration-log.md",
)


def scaffold_preset_workspace(dest_dir: Path, name: str) -> list[Path]:
    """Create a new preset engineering workspace from packaged templates."""
    clean_name = name.strip() or "NewPreset"
    dest_dir.mkdir(parents=True, exist_ok=True)
    pkg = resources.files("at5_forge.templates")
    written: list[Path] = []
    for fname in _TEMPLATE_FILES:
        content = pkg.joinpath(fname).read_text(encoding="utf-8")
        content = content.replace("__PRESET_NAME__", clean_name)
        out_path = dest_dir / fname
        out_path.write_text(content, encoding="utf-8", newline="\n")
        written.append(out_path)
    return written
