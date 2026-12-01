"""Offline CLI tests for install, daemon start/status/stop, profile-ref, and auto-test."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from at5_forge.cli.main import main as cli_main
from at5_forge.inventory.models import save_inventory_atomic
from at5_forge.templates import scaffold_preset_workspace
from at5_forge.vst3.daemon import DaemonServer
from tests.test_ir_and_validator import _make_sample_inventory
from tests.test_mcp_and_presets import _create_min_presets_db


def test_cli_install_plain_json_no_db_and_errors(tmp_path: Path, capsys: object) -> None:
    ws = tmp_path / "ws"
    scaffold_preset_workspace(ws, "InstTone")
    bp_path = ws / "03-at5-blueprint.yaml"
    inv_path = tmp_path / "inv.json"
    save_inventory_atomic(inv_path, _make_sample_inventory(authorized_amp=True))

    # Missing inventory
    assert cli_main(["install", str(bp_path), "--inventory", str(tmp_path / "missing.json"), "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False  # type: ignore[attr-defined]

    # Invalid blueprint YAML
    bad_bp = tmp_path / "bad.yaml"
    bad_bp.write_text("schema_version: '999'\n", encoding="utf-8")
    assert cli_main(["install", str(bad_bp), "--inventory", str(inv_path)]) == 1
    _ = capsys.readouterr()  # type: ignore[attr-defined]

    # --no-db + plain text
    out_at5p = tmp_path / "out" / "InstTone.at5p"
    assert cli_main(["install", str(bp_path), "--out", str(out_at5p), "--inventory", str(inv_path), "--no-db"]) == 0
    plain = capsys.readouterr().out  # type: ignore[attr-defined]
    assert "db_updated=False" in plain and out_at5p.is_file()

    # Missing Presets.db warns cleanly in plain text
    assert cli_main(["install", str(bp_path), "--out", str(out_at5p), "--inventory", str(inv_path), "--db", str(tmp_path / "nope.db")]) == 0
    warn_out = capsys.readouterr().out  # type: ignore[attr-defined]
    assert "WARNING:" in warn_out

    # Valid Presets.db --json
    db_path = tmp_path / "Presets.db"
    _create_min_presets_db(db_path)
    assert cli_main(["install", str(bp_path), "--out", str(out_at5p), "--inventory", str(inv_path), "--db", str(db_path), "--json"]) == 0
    res = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]
    assert res["ok"] is True and res["db_updated"] is True


def test_cli_daemon_start_status_and_stop_roundtrip(tmp_path: Path, capsys: object) -> None:
    state_dir = tmp_path / "daemon_state"
    # Status & stop when not running
    assert cli_main(["daemon", "status", "--state-dir", str(state_dir), "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["running"] is False  # type: ignore[attr-defined]
    assert cli_main(["daemon", "stop", "--state-dir", str(state_dir), "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False  # type: ignore[attr-defined]

    # Start daemon in background thread and stop via CLI
    rc_holder: list[int] = []

    def _run_start() -> None:
        rc_holder.append(cli_main(["daemon", "start", "--mock", "--state-dir", str(state_dir), "--json"]))

    t = threading.Thread(target=_run_start, daemon=True)
    t.start()
    try:
        deadline = time.perf_counter() + 10.0
        while not (state_dir / "daemon.json").is_file():
            assert time.perf_counter() < deadline, "Timed out waiting for daemon.json"
            time.sleep(0.05)
        time.sleep(0.05)
        _ = capsys.readouterr()  # type: ignore[attr-defined]  # flush daemon start line

        assert cli_main(["daemon", "status", "--state-dir", str(state_dir), "--json"]) == 0
        st = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]
        assert st["running"] is True and st["backend"] == "mock"

        assert cli_main(["daemon", "stop", "--state-dir", str(state_dir), "--json"]) == 0
        _ = capsys.readouterr()  # type: ignore[attr-defined]
    finally:
        t.join(timeout=6.0)
    assert rc_holder == [0]


def test_cli_auto_test_di_manifest_reuse_daemon_and_errors(tmp_path: Path, capsys: object) -> None:
    inv_path = tmp_path / "inv.json"
    save_inventory_atomic(inv_path, _make_sample_inventory(authorized_amp=True))

    # Missing profile-ref audio & alerts plain output
    assert cli_main(["profile-ref", str(tmp_path / "missing.wav"), "--json"]) == 1
    _ = capsys.readouterr()  # type: ignore[attr-defined]

    sr = 24000
    t = np.arange(sr * 2, dtype=np.float64) / sr
    bleed = (0.2 * np.sin(2 * np.pi * 45 * t) + 0.35 * np.sin(2 * np.pi * 8000 * t)).astype(np.float32)
    ref_wav = tmp_path / "bleed.wav"
    sf.write(str(ref_wav), bleed, sr, subtype="FLOAT")
    assert cli_main(["profile-ref", str(ref_wav)]) == 0
    assert "ALERT:" in capsys.readouterr().out  # type: ignore[attr-defined]

    # Missing inventory / missing target in auto-test
    ws = tmp_path / "ws"
    scaffold_preset_workspace(ws, "AutoCli")
    assert cli_main(["auto-test", str(ws), "--inventory", str(tmp_path / "noinv.json")]) == 1
    assert cli_main(["auto-test", str(tmp_path / "nowhere"), "--inventory", str(inv_path), "--json"]) == 1
    _ = capsys.readouterr()  # type: ignore[attr-defined]

    # Build compact 6s DI WAV (with manifest AND without manifest fallback)
    dur_s = 6.0
    di_wav = tmp_path / "user_di.wav"
    td = np.arange(int(dur_s * sr), dtype=np.float64) / sr
    di_sig = (0.25 * np.sin(2.0 * np.pi * 110.0 * td) + 0.05 * np.sin(2.0 * np.pi * 1800.0 * td)).astype(np.float32)
    di_sig[: int(0.9 * sr)] = 0.0
    sf.write(str(di_wav), di_sig, sr, subtype="FLOAT")

    manifest_path = tmp_path / "di_man.json"
    manifest_path.write_text(
        json.dumps({
            "schema_version": "1.0",
            "sample_rate": sr,
            "pickup_class": "humbucker_paf",
            "tuning_root_hz": 82.41,
            "anchor_segment": "power_chord_sustain",
            "segments": [
                {"name": "silence_pre", "start_s": 0.0, "end_s": 0.9},
                {"name": "chug_isolated", "start_s": 0.9, "end_s": 2.2},
                {"name": "power_chord_sustain", "start_s": 2.2, "end_s": 3.5},
                {"name": "lead_sustain_decay", "start_s": 3.5, "end_s": 4.8},
                {"name": "dynamic_touch", "start_s": 4.8, "end_s": 6.0},
            ],
        }),
        encoding="utf-8",
    )

    # Reuse already running DaemonServer via --state-dir and plain output
    state_dir = tmp_path / "dstate"
    srv = DaemonServer(backend="mock", max_reloads=50, state_dir=state_dir)
    srv.start()
    try:
        rc1 = cli_main([
            "auto-test", str(ws / "03-at5-blueprint.yaml"),
            "--inventory", str(inv_path),
            "--di", str(di_wav),
            "--manifest", str(manifest_path),
            "--state-dir", str(state_dir),
            "--out-dir", str(tmp_path / "out1"),
        ])
        out1 = capsys.readouterr().out  # type: ignore[attr-defined]
        assert rc1 in (0, 1) and "auto-test" in out1 and (tmp_path / "out1" / "test-report.json").is_file()

        # Without --manifest exercises continuous musical stem mode
        rc2 = cli_main([
            "auto-test", str(ws),
            "--inventory", str(inv_path),
            "--di", str(di_wav),
            "--calibrate",
            "--state-dir", str(state_dir),
            "--out-dir", str(tmp_path / "out2"),
            "--json",
        ])
        p2 = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]
        assert rc2 in (0, 1) and p2["preset_name"] == "AutoCli" and p2["di_source"] == "user_di"
        rep2 = json.loads((tmp_path / "out2" / "test-report.json").read_text(encoding="utf-8"))
        assert "schroeder_r2" not in rep2["metrics"] and "cr_eff" not in rep2["metrics"]
    finally:
        srv.stop()


def test_cli_commands_error_paths_and_plain_outputs(tmp_path: Path, capsys: object) -> None:
    inv_path = tmp_path / "inv.json"
    save_inventory_atomic(inv_path, _make_sample_inventory(authorized_amp=True))
    ws = tmp_path / "ws"
    scaffold_preset_workspace(ws, "CmdErrTone")

    # Root help (no command -> 0) and info plain output
    assert cli_main([]) == 0
    assert cli_main(["info"]) == 0
    _ = capsys.readouterr()  # type: ignore[attr-defined]

    # Inventory errors & unknown slug
    assert cli_main(["inventory", "summary", "--inventory", str(tmp_path / "missing.json")]) == 1
    assert cli_main(["inventory", "inspect", "nonexistent-slug", "--inventory", str(inv_path)]) == 1

    # Validate errors (missing file, bad YAML, missing inventory, typo blueprint)
    assert cli_main(["validate", str(tmp_path / "missing.yaml")]) == 1
    bad_y = tmp_path / "bad.yaml"
    bad_y.write_text("schema_version: 'bad'\n", encoding="utf-8")
    assert cli_main(["validate", str(bad_y)]) == 1
    assert cli_main(["validate", str(ws / "03-at5-blueprint.yaml"), "--inventory", str(tmp_path / "missing.json")]) == 1

    typo_bp = (ws / "03-at5-blueprint.yaml").read_text(encoding="utf-8").replace("brit-8000", "typo-amp")
    typo_path = tmp_path / "typo_bp.yaml"
    typo_path.write_text(typo_bp, encoding="utf-8")
    assert cli_main(["validate", str(typo_path), "--inventory", str(inv_path)]) == 1
    val_out = capsys.readouterr().out  # type: ignore[attr-defined]
    assert "did_you_mean:" in val_out and "hint:" in val_out

    # Compile error path (missing inventory -> 1)
    assert cli_main(["compile", str(ws / "03-at5-blueprint.yaml"), "--out", str(tmp_path / "o.at5p"), "--inventory", str(tmp_path / "missing.json")]) == 1
    _ = capsys.readouterr()  # type: ignore[attr-defined]


def test_load_di_for_run_prefers_downloaded_suite_and_falls_back_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from at5_forge.cli.calibrate_cmds import _default_di_manifest, _describe_di_source, _load_di_for_run
    from at5_forge.dsp.probes import generate_synthetic_di_suite
    from at5_forge.ir.targets import TargetsSpec

    data_dir = tmp_path / "at5data"
    suite_dir = data_dir / "di-suite"
    suite_dir.mkdir(parents=True)
    monkeypatch.setenv("AT5_DATA_DIR", str(data_dir))
    monkeypatch.setenv("AT5_CACHE_DIR", str(tmp_path / "at5cache"))

    # Missing suite -> synthetic_fallback
    tg = TargetsSpec()
    assert _describe_di_source(None, prefer_local_di=True) == "synthetic_fallback"
    _, _, segs_syn, _ = _load_di_for_run(None, None, tg, prefer_local_di=False)
    assert "chug_isolated" in segs_syn and "power_chord_sustain" in segs_syn

    # Create valid 22s WAV inside AT5_DATA_DIR/di-suite/at5_di_suite_48k_24bit.wav
    syn, _ = generate_synthetic_di_suite(sr=48000, tuning_root_hz=82.41)
    suite_wav = suite_dir / "at5_di_suite_48k_24bit.wav"
    sf.write(str(suite_wav), syn, 48000, subtype="PCM_24")

    assert _describe_di_source(None, prefer_local_di=True) == "local_suite"
    _, sr_local, segs_local, _ = _load_di_for_run(None, None, tg, prefer_local_di=True)
    assert sr_local == 48000 and len(segs_local) == 8

    # Built-in manifest fallback when neither di_dir nor cwd holds di-suite/di-manifest.json
    monkeypatch.chdir(tmp_path)
    man_fallback = _default_di_manifest(tmp_path / "empty_di")
    assert len(man_fallback.segments) == 8 and man_fallback.license == "MIT"
