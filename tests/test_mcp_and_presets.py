"""Tests for flagship CS Free presets and JSON-RPC 2.0 MCP stdio server."""

from __future__ import annotations

import io
import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from at5_forge import __version__
from at5_forge.inventory.models import save_inventory_atomic
from at5_forge.ir.blueprint import load_blueprint_yaml
from at5_forge.ir.targets import load_targets_yaml
from at5_forge.ir.validator import validate_blueprint
from at5_forge.mcp import TOOL_DEFINITIONS, MCPServer, serve_stdio
from tests.test_ir_and_validator import _make_sample_inventory

REPO_ROOT = Path(__file__).resolve().parent.parent


def _create_min_presets_db(db_path: Path) -> None:
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            """
            CREATE TABLE pXcPresets (
                Id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
                UserId varchar(25) NOT NULL DEFAULT '',
                Product varchar(2) NOT NULL DEFAULT '',
                OriginalFileName varchar(255) UNIQUE,
                FileFolder varchar(255) DEFAULT '',
                Favorite integer DEFAULT 0,
                Date date DEFAULT CURRENT_TIMESTAMP,
                Name varchar(64) NOT NULL DEFAULT '',
                Description text,
                Downloads integer DEFAULT NULL,
                Keywords varchar(255) DEFAULT '',
                Song varchar(255) DEFAULT '',
                Album varchar(255) DEFAULT '',
                ATInstrumentsType integer DEFAULT NULL,
                ATPickupType integer DEFAULT NULL,
                ATPickupPositions integer DEFAULT NULL,
                ATSoundCharacter integer DEFAULT NULL,
                ATGenre integer DEFAULT NULL,
                SongStructureElement integer DEFAULT NULL,
                MadeWith varchar(128) DEFAULT '',
                tstamp timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
                ATInstrument INTEGER DEFAULT NULL
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


def test_flagship_cs_free_presets_parse_and_validate_cleanly() -> None:
    inv = _make_sample_inventory(authorized_amp=True)
    for slug in ("cs-free-brit-crunch", "cs-free-edge-clean", "cs-free-tight-high-gain"):
        ws = REPO_ROOT / "presets" / slug
        assert (ws / "01-research.md").is_file()
        assert (ws / "04-calibration-log.md").is_file()
        targets = load_targets_yaml(ws / "02-spec-targets.yaml")
        bp = load_blueprint_yaml(ws / "03-at5-blueprint.yaml")
        assert bp.required_tier == "cs_free"
        assert bp.topology == "single_chain_v1"
        assert targets.schema_version == "1.0"
        res_schema = validate_blueprint(bp, None)
        assert res_schema.ok and len(res_schema.errors) == 0
        res_inv = validate_blueprint(bp, inv)
        assert res_inv.ok and len(res_inv.errors) == 0


def _call_tool(srv: MCPServer, req_id: int, name: str, arguments: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    resp = srv.handle_request({"jsonrpc": "2.0", "id": req_id, "method": "tools/call", "params": {"name": name, "arguments": arguments}})
    assert resp is not None and "result" in resp
    res = resp["result"]
    payload = json.loads(res["content"][0]["text"])
    return payload, bool(res["isError"])


def test_mcp_server_jsonrpc_protocol_and_all_6_tools(tmp_path: Path) -> None:
    srv = MCPServer()

    init = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init is not None
    assert init["result"]["serverInfo"]["version"] == __version__
    assert init["result"]["protocolVersion"] == "2024-11-05"

    assert srv.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert srv.handle_request({"jsonrpc": "2.0", "id": 2, "method": "ping"}) == {"jsonrpc": "2.0", "id": 2, "result": {}}

    listed = srv.handle_request({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    assert listed is not None
    names = [t["name"] for t in listed["result"]["tools"]]
    assert names == [t["name"] for t in TOOL_DEFINITIONS]
    assert len(names) == 11

    unknown_m = srv.handle_request({"jsonrpc": "2.0", "id": 4, "method": "no/such/method"})
    assert unknown_m is not None and unknown_m["error"]["code"] == -32601

    _, is_err = _call_tool(srv, 5, "nonexistent_tool", {})
    assert is_err is True

    inv_path = tmp_path / "inventory.json"
    save_inventory_atomic(inv_path, _make_sample_inventory(authorized_amp=True))

    p_sum, err = _call_tool(srv, 6, "at5_inventory_query", {"mode": "summary", "inventory_path": str(inv_path)})
    assert not err and p_sum["total_items"] >= 5

    p_sch, err = _call_tool(srv, 7, "at5_inventory_query", {"mode": "search", "category": "amp", "inventory_path": str(inv_path)})
    assert not err and p_sch["count"] == 1

    p_ins, err = _call_tool(srv, 8, "at5_inventory_query", {"mode": "inspect", "slug": "brit-8000", "inventory_path": str(inv_path)})
    assert not err and p_ins["slug"] == "brit-8000"

    ws = tmp_path / "mcp_ws"
    p_new, err = _call_tool(srv, 9, "at5_new_preset", {"dest_dir": str(ws), "name": "McpTone"})
    assert not err and len(p_new["files"]) == 5
    assert (ws / "00-session-log.md").is_file()

    p_val, err = _call_tool(srv, 10, "at5_validate", {"path": str(ws / "03-at5-blueprint.yaml"), "inventory_path": str(inv_path)})
    assert not err and p_val["ok"] is True

    out_at5p = tmp_path / "compiled.at5p"
    p_comp, err = _call_tool(srv, 11, "at5_compile_or_install", {"blueprint_path": str(ws / "03-at5-blueprint.yaml"), "out_path": str(out_at5p), "inventory_path": str(inv_path)})
    assert not err and p_comp["schema_version"] == "2" and out_at5p.is_file()

    db_path = tmp_path / "Presets.db"
    _create_min_presets_db(db_path)
    inst_at5p = tmp_path / "installed.at5p"
    p_inst, err = _call_tool(
        srv, 12, "at5_compile_or_install",
        {"blueprint_path": str(ws / "03-at5-blueprint.yaml"), "out_path": str(inst_at5p), "install": True, "verify_boot": True, "mock": True, "db_path": str(db_path), "inventory_path": str(inv_path)},
    )
    assert not err and p_inst["db_updated"] is True and p_inst["boot_health"]["ok"] is True

    wav_path = tmp_path / "ref.wav"
    t = np.arange(48000, dtype=np.float32) / 48000
    sf.write(str(wav_path), 0.25 * np.sin(2.0 * np.pi * 440.0 * t), 48000, subtype="FLOAT")
    ref_json = tmp_path / "ref.json"
    p_ref, err = _call_tool(srv, 13, "at5_profile_reference", {"audio_path": str(wav_path), "out_json_path": str(ref_json)})
    assert not err and p_ref["advisory_only"] is True and ref_json.is_file()

    p_auto, err = _call_tool(
        srv, 14, "at5_auto_test",
        {"target_path": str(ws), "inventory_path": str(inv_path), "mock": True, "calibrate": False},
    )
    assert not err and Path(p_auto["report_json"]).is_file() and Path(p_auto["plots_png"]).is_file()

    # Async job + polling via at5_job_status
    import time

    p_async, err = _call_tool(
        srv, 15, "at5_auto_test",
        {"target_path": str(ws), "inventory_path": str(inv_path), "mock": True, "calibrate": False, "async_job": True},
    )
    assert not err and p_async["async"] is True
    job_id = p_async["job_id"]
    job_res: dict[str, Any] = {}
    for _ in range(300):
        job_res, err = _call_tool(srv, 16, "at5_job_status", {"job_id": job_id})
        assert not err
        if job_res["status"] != "running":
            break
        time.sleep(0.05)
    assert job_res["status"] == "done" and Path(job_res["result"]["report_json"]).is_file()

    # Probe auth + render preview + verify install + daemon control (mock)
    p_probe, err = _call_tool(
        srv, 17, "at5_probe_auth",
        {"slugs": ["brit-8000"], "inventory_path": str(inv_path), "mock": True, "state_dir": str(tmp_path / "ds_p")},
    )
    assert not err and p_probe["probed"] == 1 and p_probe["authorized"] == 1

    prev_wav = tmp_path / "preview.wav"
    p_prev, err = _call_tool(
        srv, 18, "at5_render_preview",
        {"blueprint_path": str(ws / "03-at5-blueprint.yaml"), "out_wav_path": str(prev_wav), "inventory_path": str(inv_path), "mock": True, "state_dir": str(tmp_path / "ds_r")},
    )
    assert not err and prev_wav.is_file() and p_prev["sample_rate"] > 0

    p_ver, err = _call_tool(
        srv, 19, "at5_verify_install",
        {"at5p_path": str(inst_at5p), "blueprint_path": str(ws / "03-at5-blueprint.yaml"), "db_path": str(db_path), "inventory_path": str(inv_path), "mock": True, "run_dsp_audit": True},
    )
    assert not err and p_ver["boot_health"]["ok"] is True and p_ver["xml_match"] is True and p_ver["db"]["integrity"] == "ok" and p_ver["dsp_audit"] is not None

    ds_ctrl = tmp_path / "ds_ctrl"
    try:
        p_st, err = _call_tool(srv, 20, "at5_daemon_control", {"action": "start", "mock": True, "state_dir": str(ds_ctrl)})
        assert not err and p_st["running"] is True
        p_stat, err = _call_tool(srv, 21, "at5_daemon_control", {"action": "status", "state_dir": str(ds_ctrl)})
        assert not err and p_stat["running"] is True
    finally:
        p_stop, err = _call_tool(srv, 22, "at5_daemon_control", {"action": "stop", "state_dir": str(ds_ctrl)})
        assert not err and p_stop["running"] is False


def test_mcp_stdio_subprocess_roundtrip() -> None:
    reqs = "\n".join([
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
    ]) + "\n"
    proc = subprocess.run(
        [sys.executable, "-m", "at5_forge.mcp.server"],
        input=reqs,
        text=True,
        capture_output=True,
        check=True,
        timeout=15.0,
    )
    lines = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
    assert len(lines) == 2
    assert lines[0]["result"]["serverInfo"]["version"] == __version__
    assert len(lines[1]["result"]["tools"]) == 11


def test_mcp_content_length_framing_errors_and_tool_edge_cases(tmp_path: Path) -> None:
    msg1 = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    framed = (
        f"Content-Length: {len(msg1.encode('utf-8'))}\r\n\r\n{msg1}\n"
        f"{json.dumps({'jsonrpc': '2.0', 'method': 'notifications/cancelled'})}\n"
        f"{json.dumps({'jsonrpc': '2.0', 'method': 'ping'})}\n"
        f"{json.dumps({'jsonrpc': '2.0', 'method': 'unknown/notif'})}\n"
        "{bad_json\n"
        "[1, 2, 3]\n"
    )
    out_buf = io.StringIO()
    assert serve_stdio(io.StringIO(framed), out_buf) == 0
    raw = out_buf.getvalue()
    assert "Content-Length:" in raw and "-32700" in raw and "-32600" in raw

    srv = MCPServer()
    inv_path = tmp_path / "inv.json"
    save_inventory_atomic(inv_path, _make_sample_inventory(authorized_amp=True))
    ws = tmp_path / "ws"
    _, _ = _call_tool(srv, 10, "at5_new_preset", {"dest_dir": str(ws), "name": "ErrTone"})

    for name, args in [
        ("at5_inventory_query", {"mode": "summary", "inventory_path": str(tmp_path / "missing.json")}),
        ("at5_inventory_query", {"mode": "bad_mode", "inventory_path": str(inv_path)}),
        ("at5_inventory_query", {"mode": "inspect", "inventory_path": str(inv_path)}),
        ("at5_validate", {"path": str(tmp_path / "missing.yaml")}),
        ("at5_compile_or_install", {"blueprint_path": str(ws / "03-at5-blueprint.yaml"), "inventory_path": str(inv_path)}),
    ]:
        _, is_err = _call_tool(srv, 11, name, args)
        assert is_err is True

    targets_res, err_t = _call_tool(srv, 12, "at5_validate", {"path": str(ws / "02-spec-targets.yaml")})
    assert not err_t and targets_res["kind"] == "targets"
