"""Direct unit tests for WorkerSession, settle helpers, and WorkerJob POSIX/Win32 guards."""

from __future__ import annotations

import os
import signal
import subprocess
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf

from at5_forge.compiler.compile_at5p import compile_blueprint_to_xml
from at5_forge.ir.blueprint import PresetBlueprint, load_blueprint_yaml
from at5_forge.templates import scaffold_preset_workspace
from at5_forge.vst3 import job_object, worker
from at5_forge.vst3.mock_engine import MockPluginEngine
from tests.test_ir_and_validator import _make_sample_inventory


def test_wiener_flatness_edges_and_signal_discrimination() -> None:
    assert worker._wiener_flatness_200_8k(np.zeros(16, dtype=np.float32), 44100) == 0.0
    assert worker._wiener_flatness_200_8k(np.zeros(2048, dtype=np.float32), 44100) == 0.0

    sr = 44100
    t = np.arange(sr // 2, dtype=np.float64) / sr
    sine = np.sin(2.0 * np.pi * 1000.0 * t).astype(np.float32)
    noise = np.random.default_rng(7).standard_normal(sr // 2).astype(np.float32)
    assert worker._wiener_flatness_200_8k(sine, sr) < 0.25
    assert worker._wiener_flatness_200_8k(noise, sr) > 0.75


def test_settle_engine_convergence_and_mock_shortcut(monkeypatch: pytest.MonkeyPatch) -> None:
    eng = MockPluginEngine()
    assert worker._settle_engine(eng, is_mock=True) == 0.0

    # Shorten Win32 wait constants to test convergence loop without real sleep
    monkeypatch.setattr(worker, "_WIN32", False)
    monkeypatch.setattr(worker, "SETTLE_MIN_WIN32_PUMP_S", 0.01)
    monkeypatch.setattr(worker, "SETTLE_MAX_WAIT_S", 0.30)
    monkeypatch.setattr(worker.time, "sleep", lambda _s: None)
    elapsed = worker._settle_engine(eng, sr=22050, is_mock=False)
    assert elapsed >= 0.0


def test_worker_session_ping_render_canary_reflect_and_errors(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    scaffold_preset_workspace(ws, "WorkerTone")
    bp = load_blueprint_yaml(ws / "03-at5-blueprint.yaml")
    inv = _make_sample_inventory(authorized_amp=True)
    xml_ok = compile_blueprint_to_xml(bp, inv)

    demo_d = bp.model_dump()
    demo_d["meta"]["keywords"] = "demo_hiss"
    xml_demo = compile_blueprint_to_xml(PresetBlueprint.model_validate(demo_d), inv)

    eng = MockPluginEngine()
    sess = worker.WorkerSession(eng, "mock")

    ping = sess.handle_command({"cmd": "ping"})
    assert ping["ok"] is True and ping["backend"] == "mock"

    in_mono = tmp_path / "in_mono.wav"
    out_wav = tmp_path / "out.wav"
    sr = 22050
    sig = (0.25 * np.sin(2.0 * np.pi * 220.0 * np.arange(sr // 4) / sr)).astype(np.float32)
    sf.write(str(in_mono), sig, sr, subtype="FLOAT")

    r1 = sess.handle_command({"cmd": "render", "preset_xml": xml_ok, "preset_name": "W", "input_wav": str(in_mono), "output_wav": str(out_wav)})
    assert r1["ok"] is True and r1["cache_hit"] is False and out_wav.is_file()

    # Second call identical -> cache_hit=True
    r2 = sess.handle_command({"cmd": "render", "preset_xml": xml_ok, "preset_name": "W", "input_wav": str(in_mono), "output_wav": str(out_wav)})
    assert r2["cache_hit"] is True

    # Canary licensed vs demo_hiss
    c_ok = sess.handle_command({"cmd": "canary", "preset_xml": xml_ok, "preset_name": "L", "sample_rate": 22050})
    assert c_ok["authorized"] is True
    c_demo = sess.handle_command({"cmd": "canary", "preset_xml": xml_demo, "preset_name": "D", "sample_rate": 22050})
    assert c_demo["authorized"] is False

    # Canary must also detect right-channel-only demo hiss
    class _RightOnlyHissEngine(MockPluginEngine):
        def __call__(self, audio: np.ndarray, sample_rate: int, reset: bool = False) -> np.ndarray:
            out = super().__call__(audio, sample_rate, reset=reset)
            rng = np.random.default_rng(123)
            out[1] = out[1] + (0.25 * rng.standard_normal(out.shape[1])).astype(np.float32)
            return out

    sess_r = worker.WorkerSession(_RightOnlyHissEngine(), "mock")
    c_right = sess_r.handle_command({"cmd": "canary", "preset_xml": xml_ok, "preset_name": "ROnly", "sample_rate": 22050})
    assert c_right["authorized"] is False

    refl = sess.handle_command({"cmd": "reflect", "preset_xml": xml_ok, "preset_name": "R"})
    assert refl["ok"] is True and "AmpA" in refl["reflected"] and "CabA" in refl["reflected"]

    unk = sess.handle_command({"cmd": "unknown_op"})
    assert unk["ok"] is False

    loaded_eng, backend = worker._load_engine(None, use_mock=True)
    assert backend == "mock" and loaded_eng.reported_latency_samples == 7
    with pytest.raises(ValueError):
        worker._load_engine(None, use_mock=False)


def test_worker_job_posix_and_missing_handle_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeProc:
        def __init__(self, alive: bool = True, handle: Any = 0) -> None:
            self.pid = 4242
            self._handle = handle
            self._alive = alive
            self.killed = False
            self.waited = False

        def poll(self) -> int | None:
            return None if self._alive else 0

        def kill(self) -> None:
            self.killed = True
            self._alive = False

        def wait(self, timeout: float | None = None) -> int:
            self.waited = True
            if timeout == 3.0 and self._alive:
                raise subprocess.TimeoutExpired(cmd="fake", timeout=timeout)
            return 0

    # Win32 missing _handle raises RuntimeError
    if job_object._WIN32:
        with pytest.raises(RuntimeError, match="_handle"):
            job_object.WorkerJob(_FakeProc(handle=None))  # type: ignore[arg-type]

    # Exercise POSIX killpg branch cleanly via monkeypatch
    monkeypatch.setattr(job_object, "_WIN32", False)
    kill_calls: list[tuple[int, int]] = []

    def _fake_killpg(pid: int, sig: int) -> None:
        kill_calls.append((pid, sig))
        if len(kill_calls) > 1:
            raise OSError("already dead")

    monkeypatch.setattr(os, "killpg", _fake_killpg, raising=False)
    monkeypatch.setattr(signal, "SIGKILL", 9, raising=False)

    p1 = _FakeProc(alive=True)
    j1 = job_object.WorkerJob(p1)  # type: ignore[arg-type]
    j1.terminate_immediately()
    assert kill_calls == [(4242, 9)] and p1.waited is True
    j1.close()

    # Second call triggers OSError -> fallback to proc.kill()
    p2 = _FakeProc(alive=True)
    j2 = job_object.WorkerJob(p2)  # type: ignore[arg-type]
    j2.terminate_immediately()
    assert p2.killed is True


def test_worker_main_in_process_loop(monkeypatch: pytest.MonkeyPatch, capsys: object) -> None:
    import io

    script = (
        "\n"
        "{bad json\n"
        '{"cmd": "ping"}\n'
        '{"cmd": "raise_test"}\n'
        '{"cmd": "shutdown"}\n'
    )
    monkeypatch.setattr(worker.sys, "stdin", io.StringIO(script))
    monkeypatch.setattr(worker.os, "_exit", lambda code: (_ for _ in ()).throw(SystemExit(code)))

    with pytest.raises(SystemExit) as exc:
        worker.main(["--mock"])
    assert exc.value.code == 0

    lines = [line for line in capsys.readouterr().out.strip().splitlines() if line.strip()]  # type: ignore[attr-defined]
    assert '"status": "ready"' in lines[0]
    assert "Invalid JSON" in lines[1]
    assert '"ok": true' in lines[2]
    assert '"ok": false' in lines[3]
    assert '"shutdown": true' in lines[4]
