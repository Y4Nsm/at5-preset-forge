"""Integration tests for DaemonServer + isolated mock worker subprocess."""

from __future__ import annotations

import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import numpy as np
import pytest

from at5_forge.compiler.compile_at5p import compile_blueprint_to_xml
from at5_forge.dsp.probes import generate_sine_probe
from at5_forge.ir.blueprint import PresetBlueprint, load_blueprint_yaml
from at5_forge.templates import scaffold_preset_workspace
from at5_forge.vst3.daemon import DaemonClient, DaemonServer
from tests.test_ir_and_validator import _make_sample_inventory


def test_daemon_auth_render_cache_canary_reflect_and_recycle(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    scaffold_preset_workspace(ws, "DaemonTone")
    bp = load_blueprint_yaml(ws / "03-at5-blueprint.yaml")
    inv = _make_sample_inventory()
    xml_ok = compile_blueprint_to_xml(bp, inv)

    # Demo-hiss preset marked via KeyWords="demo_hiss"
    bp_demo_dict = bp.model_dump()
    bp_demo_dict["meta"]["keywords"] = "demo_hiss"
    xml_demo = compile_blueprint_to_xml(PresetBlueprint.model_validate(bp_demo_dict), inv)

    state_dir = tmp_path / "daemon_state"
    srv = DaemonServer(backend="mock", max_reloads=3, state_dir=state_dir)
    info = srv.start()
    try:
        assert (state_dir / "daemon.json").is_file()
        # Verify missing/bad X-Forge-Token returns 401
        req = Request(f"http://{info.host}:{info.port}/health", headers={"X-Forge-Token": "wrong"}, method="GET")
        with pytest.raises(HTTPError) as exc_info:
            urlopen(req, timeout=5.0)
        assert exc_info.value.code == 401

        client = DaemonClient.from_state_dir(state_dir)
        health = client.health()
        assert health["ok"] is True
        assert health["backend"] == "mock"
        assert health["reported_latency_samples"] == 7

        # Render + GUID-agnostic SHA-256 cache hit across different compile GUIDs
        sig = generate_sine_probe(220.0, 0.25, 44100, peak_dbfs=-12.0)
        out1, meta1 = client.render_array(xml_ok, sig, 44100, preset_name="ToneA")
        assert out1.shape[0] == 2
        assert meta1["cache_hit"] is False
        assert float(np.sqrt(np.mean(out1 ** 2))) > 0.005

        xml_ok_diff_guid = compile_blueprint_to_xml(bp, inv, preset_guid="11111111-1111-1111-1111-111111111111")
        out2, meta2 = client.render_array(xml_ok_diff_guid, sig, 44100, preset_name="ToneA")
        assert meta2["cache_hit"] is True
        assert np.max(np.abs(out1 - out2)) < 1e-6

        # Canary licensed vs unlicensed demo-hiss
        c_ok = client.canary(xml_ok, preset_name="LicensedTone")
        assert c_ok["authorized"] is True
        assert c_ok["burst_windows"] == 0

        # Triggers auto-recycle after max_reloads=3 (render ToneA + canary LicensedTone + canary DemoTone)
        c_demo = client.canary(xml_demo, preset_name="DemoTone")
        assert c_demo["authorized"] is False
        assert c_demo["burst_windows"] >= 1
        assert c_demo["max_peak_db"] > -45.0

        # Auto-recycled worker has reload_count == 0
        health_after = client.health()
        assert health_after["reload_count"] == 0

        # Reflect endpoint
        refl = client.reflect(xml_ok, preset_name="ReflectTone")
        assert refl["ok"] is True
        assert "AmpA" in refl["reflected"]

        # Error endpoints (404 / 400 / shutdown)
        req404 = Request(f"http://{info.host}:{info.port}/nope", headers={"X-Forge-Token": info.token}, method="GET")
        with pytest.raises(HTTPError) as e404:
            urlopen(req404, timeout=5.0)
        assert e404.value.code == 404

        req400 = Request(
            f"http://{info.host}:{info.port}/render",
            data=b"{not-json",
            headers={"X-Forge-Token": info.token, "Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(HTTPError) as e400:
            urlopen(req400, timeout=5.0)
        assert e400.value.code == 400
        # Also exercise client.shutdown() cleanly
        assert client.shutdown()["ok"] is True
        assert e400.value.code == 400
    finally:
        t0 = time.perf_counter()
        srv.stop()
        elapsed = time.perf_counter() - t0
        assert elapsed < 3.0
        assert not (state_dir / "daemon.json").exists()

    with pytest.raises(ValueError, match="vst3_path"):
        DaemonServer(backend="vst3", vst3_path=None)
    unstarted = DaemonServer(backend="mock")
    with pytest.raises(RuntimeError, match="not started"):
        _ = unstarted.port
    unstarted.stop()


def test_connect_or_spawn_recovers_from_stale_daemon_json(tmp_path: Path) -> None:
    from at5_forge.vst3.connection import connect_or_spawn_daemon

    stale_dir = tmp_path / "stale_daemon"
    stale_dir.mkdir()
    (stale_dir / "daemon.json").write_text(
        '{"host": "127.0.0.1", "port": 1, "token": "dead", "backend": "vst3", "pid": 999999}',
        encoding="utf-8",
    )
    client, ephemeral = connect_or_spawn_daemon(state_dir=stale_dir, use_mock=False, vst3_override=None) if False else (None, None)
    _ = client, ephemeral
    # With mock fallback when vst3_override is None and stale file exists (simulated via patching use_mock=False -> DaemonServer mock)
    import at5_forge.vst3.connection as conn_mod

    orig_srv = conn_mod.DaemonServer

    class _MockFallbackSrv(orig_srv):
        def __init__(self, **kwargs: object) -> None:
            kwargs["backend"] = "mock"
            kwargs["vst3_path"] = None
            super().__init__(**kwargs)  # type: ignore[arg-type]

    conn_mod.DaemonServer = _MockFallbackSrv  # type: ignore[misc]
    try:
        c, eph = connect_or_spawn_daemon(state_dir=stale_dir, use_mock=False, vst3_override=None)
        try:
            assert eph is not None
            assert not (stale_dir / "daemon.json").exists()
            assert c.health()["ok"] is True
        finally:
            if eph is not None:
                eph.stop()
    finally:
        conn_mod.DaemonServer = orig_srv  # type: ignore[misc]


def test_daemon_client_render_array_raises_on_worker_error(tmp_path: Path) -> None:
    sig = generate_sine_probe(220.0, 0.1, 22050, peak_dbfs=-12.0)
    srv = DaemonServer(backend="mock")
    srv.start()
    try:
        client = srv.client()
        # Passing corrupt XML triggers WorkerSession RuntimeError -> HTTP 500 -> DaemonClient raises
        with pytest.raises(RuntimeError):
            client.render_array("<not-valid-xml", sig, 22050)
    finally:
        srv.stop()


def test_managed_worker_timeout_terminates_hung_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    srv = DaemonServer(backend="mock", request_timeout=0.15)
    srv.start()
    try:
        assert srv.client().health()["ok"] is True
        # Drain stdout queue and block stdin write so next request hits request_timeout cleanly
        mw = srv._worker
        assert mw._job is not None and mw._job.proc.stdin is not None
        monkeypatch.setattr(mw._job.proc.stdin, "write", lambda _s: 0)
        monkeypatch.setattr(mw._job.proc.stdin, "flush", lambda: None)
        with pytest.raises(TimeoutError, match="timed out"):
            mw.request({"cmd": "ping"})
    finally:
        srv.stop()
