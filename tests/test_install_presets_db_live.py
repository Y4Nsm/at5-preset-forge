"""Live validation of 3 CS Free flagship presets and Presets.db --install test (skipped in CI)."""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from at5_forge.cli.main import main as cli_main
from at5_forge.inventory.init_cmd import build_inventory
from at5_forge.ir.blueprint import load_blueprint_yaml
from at5_forge.ir.validator import validate_blueprint
from at5_forge.paths import resolve_paths

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.vst3
def test_flagship_presets_validate_and_install_against_real_inventory_and_db_copy(
    tmp_path: Path, capsys: object
) -> None:
    paths = resolve_paths()
    if not paths.vst3_path.exists() or not paths.presets_db_path.is_file():
        pytest.skip("Real AmpliTube 5 installation / Presets.db not found")

    inv_path = tmp_path / "inv.json"
    inv, _ = build_inventory(paths, no_pak=False, output_path=inv_path)

    for slug in ("cs-free-brit-crunch", "cs-free-edge-clean", "cs-free-tight-high-gain"):
        bp = load_blueprint_yaml(REPO_ROOT / "presets" / slug / "03-at5-blueprint.yaml")
        val = validate_blueprint(bp, inv, allow_unlicensed=False)
        assert val.ok, f"CS Free flagship {slug} failed real inventory validation: {val.errors}"

    db_copy = tmp_path / "Presets.db"
    shutil.copy2(paths.presets_db_path, db_copy)

    conn = sqlite3.connect(str(db_copy))
    before_count = int(conn.execute("SELECT COUNT(*) FROM pXcPresets").fetchone()[0])
    conn.close()

    out_at5p = tmp_path / "Presets" / "at5-preset-forge" / "CS Free Brit Crunch.at5p"
    bp_file = REPO_ROOT / "presets" / "cs-free-brit-crunch" / "03-at5-blueprint.yaml"
    for _ in range(2):
        rc = cli_main([
            "install", str(bp_file),
            "--out", str(out_at5p),
            "--inventory", str(inv_path),
            "--db", str(db_copy),
            "--json",
        ])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]
        assert payload["ok"] is True
        assert payload["db_updated"] is True

    assert out_at5p.is_file()
    assert 'Version="2"' in out_at5p.read_text(encoding="utf-8")

    conn2 = sqlite3.connect(str(db_copy))
    try:
        integrity = conn2.execute("PRAGMA integrity_check").fetchone()[0]
        after_count = int(conn2.execute("SELECT COUNT(*) FROM pXcPresets").fetchone()[0])
    finally:
        conn2.close()
    assert integrity == "ok"
    assert after_count == before_count + 1
