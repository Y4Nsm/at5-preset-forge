"""Live AmpliTube 5.vst3 --probe-auth authorization & inventory filtering check (skipped in CI)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from at5_forge.inventory.init_cmd import build_inventory
from at5_forge.inventory.probe_auth import probe_inventory_authorization
from at5_forge.inventory.query import inventory_search
from at5_forge.paths import resolve_paths
from at5_forge.vst3.daemon import DaemonServer


@pytest.mark.vst3
def test_live_vst3_probe_auth_marks_cs_free_models_authorized(tmp_path: Path) -> None:
    paths = resolve_paths()
    if not paths.vst3_path.exists():
        pytest.skip(f"AmpliTube 5.vst3 not installed at {paths.vst3_path}")

    inv, _ = build_inventory(paths, no_pak=False, output_path=tmp_path / "inv.json")
    srv = DaemonServer(backend="vst3", vst3_path=paths.vst3_path, state_dir=tmp_path / "daemon")
    srv.start()
    try:
        client = srv.client()
        stats = probe_inventory_authorization(
            inv,
            client,
            slugs=["brit-8000", "4x12-brit-8000", "overscream"],
            reflect_missing_params=False,
        )
        assert stats["probed"] == 3
        assert stats["authorized"] == 3
        amps = inventory_search(inv, category="amp", licensed_only=True)
        assert any(row["slug"] == "brit-8000" for row in amps)
    finally:
        t0 = time.perf_counter()
        srv.stop()
        assert (time.perf_counter() - t0) < 3.0
