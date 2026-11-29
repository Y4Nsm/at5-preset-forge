"""Tests for CLI entrypoint and cross-platform path resolution."""

from __future__ import annotations

import json
from pathlib import Path

from at5_forge import __version__
from at5_forge.cli.main import main
from at5_forge.paths import resolve_paths


def test_resolve_paths_platform_defaults_and_overrides(tmp_path: Path) -> None:
    fake_home = tmp_path / "home"
    win_paths = resolve_paths(env={}, platform="win32", home=fake_home)
    assert win_paths.presets_dir == fake_home / "Documents" / "IK Multimedia" / "AmpliTube 5" / "Presets"
    assert win_paths.presets_db_path == fake_home / "Documents" / "IK Multimedia" / "AmpliTube 5" / "Presets.db"
    assert win_paths.pak_path is not None and win_paths.pak_path.name == "AmpliTube 5.pak"

    mac_paths = resolve_paths(env={}, platform="darwin", home=fake_home)
    assert mac_paths.pak_path is None
    assert str(mac_paths.vst3_path).endswith("AmpliTube 5.vst3")

    overridden = resolve_paths(
        env={
            "AT5_DATA_DIR": str(tmp_path / "data"),
            "AT5_CACHE_DIR": str(tmp_path / "cache"),
            "AT5_VST3_PATH": str(tmp_path / "custom.vst3"),
            "AT5_PRESETS_DIR": str(tmp_path / "presets"),
            "AT5_PRESETS_DB": str(tmp_path / "custom.db"),
            "AT5_PAK_PATH": str(tmp_path / "custom.pak"),
        },
        platform="win32",
        home=fake_home,
    )
    assert overridden.inventory_path == tmp_path / "data" / "inventory.json"
    assert overridden.daemon_state_dir == tmp_path / "cache" / "daemon"
    assert overridden.vst3_path == tmp_path / "custom.vst3"
    assert overridden.presets_dir == tmp_path / "presets"
    assert overridden.presets_db_path == tmp_path / "custom.db"
    assert overridden.pak_path == tmp_path / "custom.pak"


def test_cli_info_json_and_help(capsys: object) -> None:
    rc = main(["info", "--json"])
    assert rc == 0
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    data = json.loads(captured.out)
    assert data["version"] == __version__
    assert "inventory_path" in data["paths"]

    rc_help = main([])
    assert rc_help == 0
