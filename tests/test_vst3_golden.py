"""Live AmpliTube 5.vst3 golden test via isolated Job-Object daemon (skipped in CI)."""

from __future__ import annotations

import os
import time
from pathlib import Path

import numpy as np
import pytest

from at5_forge.compiler.compile_at5p import compile_blueprint_to_xml
from at5_forge.dsp.probes import generate_sine_probe
from at5_forge.inventory.init_cmd import build_inventory
from at5_forge.ir.blueprint import load_blueprint_yaml
from at5_forge.paths import resolve_paths
from at5_forge.templates import scaffold_preset_workspace
from at5_forge.vst3.daemon import DaemonServer


@pytest.mark.vst3
def test_live_vst3_daemon_golden_render_and_clean_shutdown(tmp_path: Path) -> None:
    paths = resolve_paths()
    if not paths.vst3_path.exists():
        pytest.skip(f"AmpliTube 5.vst3 not installed at {paths.vst3_path}")

    inv, _ = build_inventory(paths, no_pak=False, output_path=tmp_path / "inv.json")
    ws = tmp_path / "ws"
    scaffold_preset_workspace(ws, "LiveGoldenCS")
    bp = load_blueprint_yaml(ws / "03-at5-blueprint.yaml")
    xml_text = compile_blueprint_to_xml(bp, inv)

    srv = DaemonServer(backend="vst3", vst3_path=paths.vst3_path, state_dir=tmp_path / "daemon")
    srv.start()
    try:
        client = srv.client()
        health = client.health()
        assert health["ok"] is True
        assert health["backend"] == "vst3"
        assert health["reported_latency_samples"] == 7

        sig = generate_sine_probe(220.0, 0.8, 44100, peak_dbfs=-12.0)
        rendered, meta = client.render_array(xml_text, sig, 44100, preset_name="LiveGoldenCS")
        assert meta["ok"] is True
        assert rendered.shape[0] == 2
        assert float(np.sqrt(np.mean(rendered ** 2))) > 0.01

        canary = client.canary(xml_text, preset_name="LiveGoldenCS")
        assert canary["ok"] is True
        assert canary["authorized"] is True
    finally:
        t0 = time.perf_counter()
        srv.stop()
        assert (time.perf_counter() - t0) < 3.0
        _ = os.getpid()
