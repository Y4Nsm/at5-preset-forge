"""Localhost HTTP daemon with X-Forge-Token auth, worker recycling, and stdlib client."""

from __future__ import annotations

import hmac
import json
import os
import queue
import secrets
import sys
import tempfile
import threading
import time
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import numpy as np
import soundfile as sf

from at5_forge.vst3.job_object import WorkerJob


@dataclass(frozen=True, slots=True)
class DaemonConnectionInfo:
    """Connection descriptor persisted to daemon.json while server is running."""

    host: str
    port: int
    token: str
    backend: str
    pid: int


class _ManagedWorker:
    """Holds an isolated WorkerJob subprocess and serializes NDJSON calls."""

    def __init__(
        self,
        backend: str,
        vst3_path: Path | None,
        max_reloads: int,
        request_timeout: float = 120.0,
    ) -> None:
        self.backend = backend
        self.vst3_path = vst3_path
        self.max_reloads = max_reloads
        self.request_timeout = request_timeout
        self._lock = threading.Lock()
        self._job: WorkerJob | None = None
        self._stdout_q: queue.Queue[str | None] = queue.Queue()
        self._reloads_since_boot = 0
        self._boot_worker()

    def _start_reader(self, job: WorkerJob) -> queue.Queue[str | None]:
        q: queue.Queue[str | None] = queue.Queue()

        def _pump() -> None:
            assert job.proc.stdout is not None
            try:
                for line in job.proc.stdout:
                    q.put(line)
            finally:
                q.put(None)

        threading.Thread(target=_pump, daemon=True).start()
        return q

    def _readline_bounded(self, timeout: float | None = None) -> str:
        t = self.request_timeout if timeout is None else timeout
        try:
            item = self._stdout_q.get(timeout=t)
        except queue.Empty as exc:
            self._stop_worker_locked()
            raise TimeoutError(f"Worker timed out after {t:.1f}s") from exc
        if item is None:
            return ""
        return item.strip()

    def _boot_worker(self) -> None:
        cmd = [sys.executable, "-m", "at5_forge.vst3.worker"]
        if self.backend == "mock":
            cmd.append("--mock")
        else:
            if self.vst3_path is None:
                raise ValueError("vst3_path is required when backend='vst3'")
            cmd.extend(["--vst3", str(self.vst3_path)])

        job = WorkerJob.spawn(cmd)
        self._job = job
        self._stdout_q = self._start_reader(job)
        boot_timeout = max(90.0 if self.backend == "vst3" else 15.0, self.request_timeout)
        ready_line = self._readline_bounded(timeout=boot_timeout)
        if not ready_line:
            stderr = job.proc.stderr.read() if job.proc.stderr else ""
            self._stop_worker_locked()
            raise RuntimeError(f"Worker failed to start: {stderr}")
        ready = json.loads(ready_line)
        if ready.get("status") != "ready":
            self._stop_worker_locked()
            raise RuntimeError(f"Unexpected worker handshake: {ready}")
        self._reloads_since_boot = 0

    def _stop_worker_locked(self) -> None:
        if self._job is None:
            return
        job = self._job
        self._job = None
        try:
            if job.proc.poll() is None and job.proc.stdin is not None:
                job.proc.stdin.write(json.dumps({"cmd": "shutdown"}) + "\n")
                job.proc.stdin.flush()
                try:
                    _ = self._stdout_q.get(timeout=2.0)
                except queue.Empty:
                    pass
                job.proc.wait(timeout=3.0)
        except Exception:
            pass
        job.terminate_immediately()
        job.close()

    def request(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self._job is None or self._job.proc.poll() is not None:
                self._boot_worker()
            assert self._job is not None and self._job.proc.stdin is not None
            self._job.proc.stdin.write(json.dumps(payload) + "\n")
            self._job.proc.stdin.flush()
            resp_line = self._readline_bounded()
            if not resp_line:
                self._stop_worker_locked()
                raise RuntimeError("Worker closed stdout unexpectedly")
            resp = json.loads(resp_line)
            if payload.get("cmd") in ("render", "canary", "reflect") and not resp.get("cache_hit", False):
                self._reloads_since_boot += 1
            if self.max_reloads > 0 and self._reloads_since_boot >= self.max_reloads:
                self._stop_worker_locked()
                self._boot_worker()
            return dict(resp)

    def close(self) -> None:
        with self._lock:
            self._stop_worker_locked()


class DaemonServer:
    """Thread-safe localhost HTTP daemon mediating access to one isolated VST3 worker."""

    def __init__(
        self,
        *,
        backend: str = "mock",
        vst3_path: Path | None = None,
        host: str = "127.0.0.1",
        port: int = 0,
        token: str | None = None,
        max_reloads: int = 25,
        state_dir: Path | None = None,
        request_timeout: float = 120.0,
    ) -> None:
        self.host = host
        self.token = token or secrets.token_hex(32)
        self.backend = backend
        self.state_dir = state_dir
        self._worker = _ManagedWorker(
            backend=backend, vst3_path=vst3_path, max_reloads=max_reloads, request_timeout=request_timeout
        )
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._port = port
        self._stop_lock = threading.Lock()

    @property
    def port(self) -> int:
        if self._httpd is None:
            raise RuntimeError("DaemonServer is not started")
        return int(self._httpd.server_address[1])

    @property
    def info(self) -> DaemonConnectionInfo:
        return DaemonConnectionInfo(host=self.host, port=self.port, token=self.token, backend=self.backend, pid=os.getpid())

    def start(self) -> DaemonConnectionInfo:
        server = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def _send_json(self, status: int, body: dict[str, Any]) -> None:
                raw = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _auth_ok(self) -> bool:
                provided = self.headers.get("X-Forge-Token", "")
                return hmac.compare_digest(provided, server.token)

            def do_GET(self) -> None:
                if not self._auth_ok():
                    self._send_json(401, {"ok": False, "error": "Unauthorized"})
                    return
                if self.path == "/health":
                    resp = server._worker.request({"cmd": "ping"})
                    self._send_json(200, resp)
                    return
                self._send_json(404, {"ok": False, "error": "Not found"})

            def do_POST(self) -> None:
                if not self._auth_ok():
                    self._send_json(401, {"ok": False, "error": "Unauthorized"})
                    return
                length = int(self.headers.get("Content-Length", "0"))
                try:
                    raw_body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                    if not isinstance(raw_body, dict):
                        raise ValueError("JSON body must be an object")
                except (json.JSONDecodeError, ValueError) as exc:
                    self._send_json(400, {"ok": False, "error": f"Invalid JSON body: {exc}"})
                    return
                body = raw_body
                if self.path in ("/render", "/canary", "/reflect"):
                    body["cmd"] = self.path.lstrip("/")
                    try:
                        resp = server._worker.request(body)
                        self._send_json(200 if resp.get("ok", True) else 500, resp)
                    except (TimeoutError, RuntimeError) as exc:
                        self._send_json(500, {"ok": False, "error": str(exc)})
                elif self.path == "/shutdown":
                    self._send_json(200, {"ok": True, "stopping": True})
                    threading.Thread(target=server.stop, daemon=True).start()
                else:
                    self._send_json(404, {"ok": False, "error": "Not found"})

        self._httpd = ThreadingHTTPServer((self.host, self._port), _Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        if self.state_dir is not None:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            (self.state_dir / "daemon.json").write_text(json.dumps(asdict(self.info), indent=2), encoding="utf-8")
        return self.info

    def stop(self) -> None:
        with self._stop_lock:
            if self._httpd is not None:
                self._httpd.shutdown()
                self._httpd.server_close()
                self._httpd = None
            if self._thread is not None:
                self._thread.join(timeout=3.0)
                self._thread = None
            self._worker.close()
            if self.state_dir is not None:
                try:
                    (self.state_dir / "daemon.json").unlink(missing_ok=True)
                except OSError:
                    pass

    def client(self) -> DaemonClient:
        return DaemonClient(host=self.host, port=self.port, token=self.token)


class DaemonClient:
    """Stdlib HTTP client for communicating with a running DaemonServer."""

    def __init__(self, host: str, port: int, token: str, timeout: float = 120.0) -> None:
        self.base_url = f"http://{host}:{port}"
        self.token = token
        self.timeout = timeout

    @classmethod
    def from_state_dir(cls, state_dir: Path, *, timeout: float = 120.0) -> DaemonClient:
        data = json.loads((state_dir / "daemon.json").read_text(encoding="utf-8"))
        return cls(host=str(data["host"]), port=int(data["port"]), token=str(data["token"]), timeout=timeout)

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        raw = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"X-Forge-Token": self.token}
        if raw is not None:
            headers["Content-Type"] = "application/json"
        req = Request(self.base_url + path, data=raw, headers=headers, method=method)
        try:
            with urlopen(req, timeout=self.timeout) as resp:
                return dict(json.loads(resp.read().decode("utf-8")))
        except HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"HTTP {exc.code} from daemon {path}: {err_body}") from exc

    def health(self) -> dict[str, Any]:
        return self._call("GET", "/health")

    def render(
        self, preset_xml: str, input_wav: Path, output_wav: Path, *, preset_name: str = "ForgePreset", bypass: bool = False
    ) -> dict[str, Any]:
        payload = {
            "preset_xml": preset_xml,
            "preset_name": preset_name,
            "bypass": bypass,
            "input_wav": str(input_wav),
            "output_wav": str(output_wav),
        }
        return self._call("POST", "/render", payload)

    def render_array(
        self,
        preset_xml: str,
        audio: np.ndarray,
        sample_rate: int,
        *,
        preset_name: str = "ForgePreset",
        bypass: bool = False,
    ) -> tuple[np.ndarray, dict[str, Any]]:
        """Write in-memory float array to temp WAV, render via daemon, and return (2, N) array."""
        with tempfile.TemporaryDirectory(prefix="at5_render_") as td:
            in_wav = Path(td) / "in.wav"
            out_wav = Path(td) / "out.wav"
            arr = np.asarray(audio, dtype=np.float32)
            sf.write(str(in_wav), arr.T if arr.ndim == 2 else arr, sample_rate, subtype="FLOAT")
            meta = self.render(preset_xml, in_wav, out_wav, preset_name=preset_name, bypass=bypass)
            if not meta.get("ok", False):
                raise RuntimeError(str(meta.get("error", "Worker render failed")))
            out_nf, _ = sf.read(str(out_wav), dtype="float32", always_2d=True)
            return np.ascontiguousarray(out_nf.T, dtype=np.float32), meta

    def canary(self, preset_xml: str, *, preset_name: str = "Canary", sample_rate: int = 44100) -> dict[str, Any]:
        return self._call("POST", "/canary", {"preset_xml": preset_xml, "preset_name": preset_name, "sample_rate": sample_rate})

    def reflect(self, preset_xml: str, *, preset_name: str = "Reflect") -> dict[str, Any]:
        return self._call("POST", "/reflect", {"preset_xml": preset_xml, "preset_name": preset_name})

    def shutdown(self) -> dict[str, Any]:
        res = self._call("POST", "/shutdown", {})
        time.sleep(0.05)
        return res
