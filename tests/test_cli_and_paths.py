"""Tests for CLI commands and cross-platform path resolution."""

from __future__ import annotations

import json
from pathlib import Path

from at5_forge import __version__
from at5_forge.cli.main import main
from at5_forge.paths import resolve_paths
from tests.conftest import make_synthetic_at5p_v2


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


def test_cli_info_and_end_to_end_init_inventory_new_validate_compile(
    tmp_path: Path, monkeypatch: object, capsys: object
) -> None:
    presets = tmp_path / "Presets"
    presets.mkdir()
    (presets / "base.at5p").write_text(make_synthetic_at5p_v2(), encoding="utf-8")
    inv_path = tmp_path / "data" / "inventory.json"

    monkeypatch.setenv("AT5_DATA_DIR", str(tmp_path / "data"))  # type: ignore[attr-defined]
    monkeypatch.setenv("AT5_CACHE_DIR", str(tmp_path / "cache"))  # type: ignore[attr-defined]
    monkeypatch.setenv("AT5_PRESETS_DIR", str(presets))  # type: ignore[attr-defined]
    monkeypatch.setenv("AT5_PRESETS_DB", str(tmp_path / "missing.db"))  # type: ignore[attr-defined]

    assert main(["info", "--json"]) == 0
    info_data = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]
    assert info_data["version"] == __version__

    assert main(["init", "--no-pak", "--output", str(inv_path), "--json"]) == 0
    init_data = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]
    assert init_data["summary"]["total_items"] >= 5

    assert main(["inventory", "summary", "--inventory", str(inv_path), "--json"]) == 0
    _ = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]

    assert main(["inventory", "search", "--category", "amp", "--inventory", str(inv_path), "--json"]) == 0
    amps = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]
    assert len(amps) == 1
    amp_slug = amps[0]["slug"]

    assert main(["inventory", "inspect", amp_slug, "--inventory", str(inv_path), "--json"]) == 0
    insp = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]
    assert insp["slug"] == amp_slug

    ws = tmp_path / "ws"
    assert main(["new-preset", str(ws), "--name", "CliTone", "--json"]) == 0
    _ = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]

    assert main(["validate", str(ws / "03-at5-blueprint.yaml"), "--schema-only", "--json"]) == 0
    val_bp = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]
    assert val_bp["ok"] is True

    assert main(["validate", str(ws / "02-spec-targets.yaml"), "--schema-only", "--json"]) == 0
    val_tg = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]
    assert val_tg["ok"] is True

    # Point blueprint slugs to mined slugs and compile via CLI
    bp_text = (ws / "03-at5-blueprint.yaml").read_text(encoding="utf-8")
    all_items = json.loads(inv_path.read_text(encoding="utf-8"))["items"]
    by_cat = {v["category"]: k for k, v in all_items.items()}
    bp_text = (
        bp_text.replace("overscream", by_cat["stomp"])
        .replace("4x12-brit-8000", by_cat["cab"])
        .replace("brit-8000", by_cat["amp"])
        .replace("brit-green", by_cat["speaker"])
        .replace("dynamic-57", by_cat["mic"])
        .replace("mid-studio", by_cat["room"])
        .replace("condenser-87-room-mic", by_cat["room_mic"])
    )
    # Remove knob_bindings strict amp param checks if mined params match
    (ws / "03-at5-blueprint.yaml").write_text(bp_text, encoding="utf-8")

    # Adjust knob bindings in blueprint to mined keys for full compile check
    import yaml

    raw_bp = yaml.safe_load((ws / "03-at5-blueprint.yaml").read_text(encoding="utf-8"))
    raw_bp["knob_bindings"] = {"amp_gain_param": "Gain"}
    raw_bp["rig"]["amp"]["params"] = {"Gain": 5.0}
    raw_bp["rig"]["stomp_pre"][0]["params"] = {"Drive": 2.0}
    (ws / "03-at5-blueprint.yaml").write_text(yaml.safe_dump(raw_bp, sort_keys=False), encoding="utf-8")

    out_at5p = tmp_path / "CliTone.at5p"
    assert main(["compile", str(ws / "03-at5-blueprint.yaml"), "--out", str(out_at5p), "--inventory", str(inv_path), "--json"]) == 0
    comp_res = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]
    assert comp_res["ok"] is True
    assert out_at5p.is_file()
