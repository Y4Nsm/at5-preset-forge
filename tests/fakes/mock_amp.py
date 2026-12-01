"""Offline deterministic mock amp and fast in-RAM MockDaemonClient fake."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import numpy as np

from at5_forge.codec.raw_state import inject_preset_into_raw_state
from at5_forge.vst3.daemon import DaemonClient
from at5_forge.vst3.mock_engine import MockPluginEngine
from at5_forge.vst3.worker import WorkerSession


class MockDaemonClient(DaemonClient):
    """In-memory DaemonClient drop-in backed by MockPluginEngine (zero WAV disk I/O)."""

    def __init__(self) -> None:
        super().__init__(host="127.0.0.1", port=0, token="mock")
        self.engine = MockPluginEngine()
        self._session = WorkerSession(self.engine, "mock")
        self._template_raw_state = bytes(self.engine.raw_state)
        self._last_digest: str | None = None
        self.reload_count: int = 0

    def health(self) -> dict[str, Any]:
        return {
            "ok": True,
            "backend": "mock",
            "reload_count": self.reload_count,
            "reported_latency_samples": self.engine.reported_latency_samples,
        }

    def render_array(
        self,
        preset_xml: str,
        audio: np.ndarray,
        sample_rate: int,
        *,
        preset_name: str = "ForgePreset",
        bypass: bool = False,
    ) -> tuple[np.ndarray, dict[str, Any]]:
        digest = hashlib.sha256(
            json.dumps([preset_xml, preset_name, bypass], sort_keys=True).encode("utf-8")
        ).hexdigest()
        cache_hit = digest == self._last_digest
        if not cache_hit:
            blob = inject_preset_into_raw_state(
                self._template_raw_state,
                preset_xml,
                preset_name=preset_name,
                preset_path="",
                bypass=bypass,
            )
            self.engine.raw_state = blob
            self._last_digest = digest
            self.reload_count += 1

        arr = np.asarray(audio, dtype=np.float32)
        if arr.ndim == 1:
            buf_2ch = np.stack([arr, arr], axis=0)
        elif arr.shape[0] != 2:
            mono = np.mean(arr, axis=0, dtype=np.float32)
            buf_2ch = np.stack([mono, mono], axis=0)
        else:
            buf_2ch = np.ascontiguousarray(arr, dtype=np.float32)

        out = np.asarray(self.engine(buf_2ch, sample_rate, reset=True), dtype=np.float32)
        return out, {
            "ok": True,
            "cache_hit": cache_hit,
            "reload_count": self.reload_count,
            "reported_latency_samples": self.engine.reported_latency_samples,
            "sample_rate": sample_rate,
            "frames": int(out.shape[1]),
        }

    def canary(self, preset_xml: str, *, preset_name: str = "Canary", sample_rate: int = 22050) -> dict[str, Any]:
        return self._session.handle_command(
            {"cmd": "canary", "preset_xml": preset_xml, "preset_name": preset_name, "sample_rate": sample_rate}
        )

    def reflect(self, preset_xml: str, *, preset_name: str = "Reflect") -> dict[str, Any]:
        return self._session.handle_command(
            {"cmd": "reflect", "preset_xml": preset_xml, "preset_name": preset_name}
        )


__all__ = ["MockDaemonClient", "MockPluginEngine"]
