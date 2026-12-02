"""Packaged preset workspace templates using importlib.resources."""

from __future__ import annotations

from importlib import resources
from pathlib import Path

import yaml

from at5_forge.ir.target_presets import build_default_targets
from at5_forge.ir.targets import PickupClass, PresetClass

_TEMPLATE_FILES: tuple[str, ...] = (
    "00-session-log.md",
    "01-research.md",
    "02-spec-targets.yaml",
    "03-at5-blueprint.yaml",
    "04-calibration-log.md",
)


def scaffold_preset_workspace(
    dest_dir: Path,
    name: str,
    *,
    preset_class: PresetClass | None = None,
    pickup_class: PickupClass | None = None,
) -> list[Path]:
    """Create a new preset engineering workspace from packaged templates."""
    clean_name = name.strip() or "NewPreset"
    dest_dir.mkdir(parents=True, exist_ok=True)
    pkg = resources.files("at5_forge.templates")
    written: list[Path] = []
    for fname in _TEMPLATE_FILES:
        if fname == "02-spec-targets.yaml" and (preset_class is not None or pickup_class is not None):
            targets = build_default_targets(
                preset_class or "crunch",
                pickup_class or "humbucker_paf",
            )
            content = yaml.safe_dump(targets.model_dump(), sort_keys=False, allow_unicode=True)
        else:
            content = pkg.joinpath(fname).read_text(encoding="utf-8")
            content = content.replace("__PRESET_NAME__", clean_name)
        out_path = dest_dir / fname
        out_path.write_text(content, encoding="utf-8", newline="\n")
        written.append(out_path)
    return written
