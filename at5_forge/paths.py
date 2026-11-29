"""Cross-platform path discovery and environment overrides for at5-preset-forge."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from platformdirs import user_cache_dir, user_data_dir

APP_NAME = "at5-preset-forge"


@dataclass(frozen=True, slots=True)
class ForgePaths:
    """Resolved filesystem paths for AmpliTube 5 artifacts and local forge state."""

    data_dir: Path
    cache_dir: Path
    inventory_path: Path
    daemon_state_dir: Path
    vst3_path: Path
    presets_dir: Path
    presets_db_path: Path
    pak_path: Path | None

    def to_dict(self) -> dict[str, str | None]:
        """Return JSON-serializable string mapping of all resolved paths."""
        return {
            "data_dir": str(self.data_dir),
            "cache_dir": str(self.cache_dir),
            "inventory_path": str(self.inventory_path),
            "daemon_state_dir": str(self.daemon_state_dir),
            "vst3_path": str(self.vst3_path),
            "presets_dir": str(self.presets_dir),
            "presets_db_path": str(self.presets_db_path),
            "pak_path": str(self.pak_path) if self.pak_path is not None else None,
        }


def _default_at5_locations(platform: str, home: Path) -> tuple[Path, Path, Path, Path | None]:
    """Return platform-default (vst3, presets_dir, presets_db, pak_path)."""
    if platform == "win32":
        prog_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        common_files = Path(os.environ.get("CommonProgramFiles", str(prog_files / "Common Files")))
        docs = home / "Documents" / "IK Multimedia" / "AmpliTube 5"
        return (
            common_files / "VST3" / "AmpliTube 5.vst3",
            docs / "Presets",
            docs / "Presets.db",
            prog_files / "IK Multimedia" / "AmpliTube 5" / "AmpliTube 5.pak",
        )
    if platform == "darwin":
        docs = home / "Documents" / "IK Multimedia" / "AmpliTube 5"
        return (
            Path("/Library/Audio/Plug-Ins/VST3/AmpliTube 5.vst3"),
            docs / "Presets",
            docs / "Presets.db",
            None,
        )
    docs = home / "Documents" / "IK Multimedia" / "AmpliTube 5"
    return (
        home / ".vst3" / "AmpliTube 5.vst3",
        docs / "Presets",
        docs / "Presets.db",
        None,
    )


def resolve_paths(
    env: Mapping[str, str] | None = None,
    *,
    platform: str | None = None,
    home: Path | None = None,
) -> ForgePaths:
    """Resolve forge data/cache directories and AmpliTube 5 paths with env overrides."""
    environ = os.environ if env is None else env
    plat = sys.platform if platform is None else platform
    user_home = Path.home() if home is None else home

    data_override = environ.get("AT5_DATA_DIR")
    cache_override = environ.get("AT5_CACHE_DIR")
    data_dir = Path(data_override) if data_override else Path(user_data_dir(APP_NAME, appauthor=False))
    cache_dir = Path(cache_override) if cache_override else Path(user_cache_dir(APP_NAME, appauthor=False))

    def_vst3, def_presets, def_db, def_pak = _default_at5_locations(plat, user_home)

    vst3_path = Path(environ["AT5_VST3_PATH"]) if environ.get("AT5_VST3_PATH") else def_vst3
    presets_dir = Path(environ["AT5_PRESETS_DIR"]) if environ.get("AT5_PRESETS_DIR") else def_presets
    presets_db_path = Path(environ["AT5_PRESETS_DB"]) if environ.get("AT5_PRESETS_DB") else def_db
    pak_override = environ.get("AT5_PAK_PATH")
    pak_path = Path(pak_override) if pak_override else def_pak

    return ForgePaths(
        data_dir=data_dir,
        cache_dir=cache_dir,
        inventory_path=data_dir / "inventory.json",
        daemon_state_dir=cache_dir / "daemon",
        vst3_path=vst3_path,
        presets_dir=presets_dir,
        presets_db_path=presets_db_path,
        pak_path=pak_path,
    )
