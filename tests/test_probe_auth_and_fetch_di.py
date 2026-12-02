"""Offline TDD tests for init --probe-auth, reflect enrichment, and SHA-256 --fetch-di."""

from __future__ import annotations

import io
import json
import tarfile
import threading
import xml.etree.ElementTree as ET
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from at5_forge.cli.main import main as cli_main
from at5_forge.dsp.di_fetch import DIFetchError, compute_sha256_file, fetch_di_suite
from at5_forge.inventory.models import GearItem, InventoryDocument, load_inventory
from at5_forge.inventory.probe_auth import build_minimal_probe_xml, probe_inventory_authorization
from at5_forge.inventory.query import inventory_search
from at5_forge.vst3.daemon import DaemonServer
from tests.conftest import make_synthetic_at5p_v2
from tests.fakes.mock_amp import MockDaemonClient


def test_probe_xml_and_authorization_reflect_updates_licensed_only() -> None:
    doc = InventoryDocument(
        generated_at="2026-11-30T00:00:00Z",
        items={
            "custom-amp": GearItem(
                slug="custom-amp",
                display_name="Custom Amp",
                category="amp",
                guid="00000000-0000-0000-0000-000000000101",
            ),
            "demo-amp": GearItem(
                slug="demo-amp",
                display_name="Demo Amp",
                short_name="demo_hiss",
                category="amp",
                guid="00000000-0000-0000-0000-000000000102",
            ),
            "test-stomp": GearItem(
                slug="test-stomp",
                display_name="Test Stomp",
                category="stomp",
                guid="00000000-0000-0000-0000-000000000103",
            ),
            "test-cab": GearItem(
                slug="test-cab",
                display_name="Test Cab",
                category="cab",
                guid="00000000-0000-0000-0000-000000000104",
            ),
            "test-loop": GearItem(
                slug="test-loop",
                display_name="Test Loop",
                category="loop_fx",
                guid="00000000-0000-0000-0000-000000000105",
            ),
            "test-rack": GearItem(
                slug="test-rack",
                display_name="Test Rack",
                category="rack",
                guid="00000000-0000-0000-0000-000000000106",
            ),
        },
    )

    for item in doc.items.values():
        xml_txt = build_minimal_probe_xml(item)
        root = ET.fromstring(xml_txt)
        assert root.attrib["Version"] == "2"

    client = MockDaemonClient()
    stats = probe_inventory_authorization(doc, client)
    assert stats["probed"] == 6
    assert stats["authorized"] == 5
    assert stats["unauthorized"] == 1
    assert doc.items["custom-amp"].authorized is True
    assert doc.items["demo-amp"].authorized is False
    assert "vst3_reflect" in doc.items["custom-amp"].source_layers
    assert "PreAmp" in doc.items["custom-amp"].params
    assert "Drive" in doc.items["test-stomp"].params

    licensed_amps = inventory_search(doc, category="amp", licensed_only=True)
    assert [row["slug"] for row in licensed_amps] == ["custom-amp"]

    # Speaker / mic probe XML activates CabA and error responses do not clobber authorized flag
    spk_item = GearItem(slug="spk-12", display_name="Spk 12", category="speaker", guid="00000000-0000-0000-0000-000000000107")
    mic_item = GearItem(slug="mic-57", display_name="Mic 57", category="mic", guid="00000000-0000-0000-0000-000000000108")
    spk_root = ET.fromstring(build_minimal_probe_xml(spk_item))
    mic_root = ET.fromstring(build_minimal_probe_xml(mic_item))
    assert spk_root.find("CabA") is not None and spk_root.find("CabA").attrib["Bypass"] == "0"  # type: ignore[union-attr]
    assert mic_root.find("./CabA/Cab").attrib["Mic0Model"] == mic_item.guid  # type: ignore[union-attr]

    class _ErrClient:
        def canary(self, *_a: object, **_kw: object) -> dict[str, object]:
            return {"ok": False, "error": "boom"}

    err_doc = InventoryDocument(generated_at="2026-12-01T00:00:00Z", items={"s": spk_item})
    err_stats = probe_inventory_authorization(err_doc, _ErrClient(), slugs=["s"])  # type: ignore[arg-type]
    assert err_stats["errors"] == 1 and err_doc.items["s"].authorized is None


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return


def _make_tar_gz(path: Path, entries: list[tuple[str, bytes, bool]]) -> None:
    with tarfile.open(path, "w:gz") as tf:
        for name, data, is_symlink in entries:
            ti = tarfile.TarInfo(name=name)
            if is_symlink:
                ti.type = tarfile.SYMTYPE
                ti.linkname = "/etc/passwd"
                tf.addfile(ti)
            else:
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))


def test_fetch_di_suite_tar_gz_wav_sha256_and_security_guards(tmp_path: Path) -> None:
    srv_dir = tmp_path / "srv"
    srv_dir.mkdir()

    good_tgz = srv_dir / "at5-di-suite-v1.0.tar.gz"
    _make_tar_gz(good_tgz, [("audio/di_test.wav", b"RIFF0000WAVE", False)])
    good_sha = compute_sha256_file(good_tgz)

    raw_wav = srv_dir / "solo.wav"
    raw_wav.write_bytes(b"RIFF1234WAVE")
    wav_sha = compute_sha256_file(raw_wav)

    evil_slip = srv_dir / "slip.tar.gz"
    _make_tar_gz(evil_slip, [("../escape.txt", b"boom", False)])

    evil_sym = srv_dir / "sym.tar.gz"
    _make_tar_gz(evil_sym, [("link.txt", b"", True)])

    manifest = tmp_path / "di-manifest.json"
    manifest.write_text(
        json.dumps({"schema_version": "1.0", "sha256": wav_sha, "segments": [{"name": "silence_pre", "start_s": 0.0, "end_s": 1.0}]}),
        encoding="utf-8",
    )

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), partial(_QuietHandler, directory=str(srv_dir)))
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        res_tgz = fetch_di_suite(tmp_path / "out_tgz", url=f"{base}/at5-di-suite-v1.0.tar.gz", expected_sha256=good_sha)
        assert res_tgz["verified_sha256"] is True
        assert (tmp_path / "out_tgz" / "audio" / "di_test.wav").read_bytes() == b"RIFF0000WAVE"

        res_wav = fetch_di_suite(tmp_path / "out_wav", url=f"{base}/solo.wav", manifest_path=manifest)
        assert res_wav["verified_sha256"] is True and (tmp_path / "out_wav" / "solo.wav").is_file()

        with pytest.raises(DIFetchError, match="SHA-256 mismatch"):
            fetch_di_suite(tmp_path / "out_bad", url=f"{base}/solo.wav", expected_sha256="0" * 64)

        with pytest.raises(DIFetchError, match="unsafe archive"):
            fetch_di_suite(tmp_path / "out_slip", url=f"{base}/slip.tar.gz")

        with pytest.raises(DIFetchError, match="special archive"):
            fetch_di_suite(tmp_path / "out_sym", url=f"{base}/sym.tar.gz")

        with pytest.raises(DIFetchError, match="Unsupported"):
            fetch_di_suite(tmp_path / "out_file", url="file:///tmp/evil.tar.gz")

        with pytest.raises(DIFetchError, match="Failed downloading"):
            fetch_di_suite(tmp_path / "out_404", url=f"{base}/does-not-exist.wav")
    finally:
        httpd.shutdown()
        httpd.server_close()
        th.join(timeout=3.0)


def test_cli_init_probe_auth_and_fetch_di_end_to_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: object
) -> None:
    presets = tmp_path / "Presets"
    presets.mkdir()
    (presets / "base.at5p").write_text(make_synthetic_at5p_v2(), encoding="utf-8")

    srv_dir = tmp_path / "srv"
    srv_dir.mkdir()
    di_file = srv_dir / "pack.wav"
    di_file.write_bytes(b"RIFF_PACK_WAV")
    di_sha = compute_sha256_file(di_file)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), partial(_QuietHandler, directory=str(srv_dir)))
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    monkeypatch.setenv("AT5_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("AT5_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("AT5_PRESETS_DIR", str(presets))
    monkeypatch.setenv("AT5_PRESETS_DB", str(tmp_path / "missing.db"))

    state_dir = tmp_path / "dstate"
    daemon = DaemonServer(backend="mock", max_reloads=20, state_dir=state_dir)
    daemon.start()
    try:
        # 1) Reuse active daemon + probe-auth + fetch-di
        rc = cli_main([
            "init", "--no-pak",
            "--probe-auth", "--probe-category", "amp", "--probe-limit", "1", "--state-dir", str(state_dir),
            "--fetch-di", "--di-url", f"{base}/pack.wav", "--di-sha256", di_sha, "--di-dir", str(tmp_path / "di_dest"),
            "--json",
        ])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]
        assert payload["probe_auth"]["authorized"] == 1
        assert payload["di_fetch"]["verified_sha256"] is True
        saved_inv = load_inventory(tmp_path / "data" / "inventory.json")
        assert len(inventory_search(saved_inv, category="amp", licensed_only=True)) == 1

        # 2) Ephemeral mock daemon via --mock --probe-slugs + bad SHA-256 exit 1
        slug = next(iter(saved_inv.items.keys()))
        rc_bad = cli_main([
            "init", "--no-pak",
            "--probe-auth", "--probe-slugs", slug, "--mock",
            "--fetch-di", "--di-url", f"{base}/pack.wav", "--di-sha256", "f" * 64, "--di-dir", str(tmp_path / "di_bad"),
            "--json",
        ])
        assert rc_bad == 1
        _ = capsys.readouterr()  # type: ignore[attr-defined]
    finally:
        daemon.stop()
        httpd.shutdown()
        httpd.server_close()
        th.join(timeout=3.0)
