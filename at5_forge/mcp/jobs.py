"""Thread-safe background job manager for asynchronous MCP auto-test runs."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class JobManager:
    """Executes long-running MCP calls on daemon threads and tracks status/results."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, dict[str, Any]] = {}

    def submit(self, fn: Callable[[], dict[str, Any]]) -> str:
        """Queue a callable on a background thread and return its unique job_id."""
        job_id = uuid.uuid4().hex[:12]
        entry: dict[str, Any] = {
            "job_id": job_id,
            "status": "running",
            "started_at": _utc_now(),
            "finished_at": None,
            "result": None,
            "error": None,
        }
        with self._lock:
            self._jobs[job_id] = entry

        def _runner() -> None:
            try:
                res = fn()
                with self._lock:
                    self._jobs[job_id].update({"status": "done", "finished_at": _utc_now(), "result": res})
            except Exception as exc:
                with self._lock:
                    self._jobs[job_id].update({"status": "error", "finished_at": _utc_now(), "error": str(exc)})

        threading.Thread(target=_runner, daemon=True).start()
        return job_id

    def get(self, job_id: str) -> dict[str, Any]:
        """Return a shallow copy of the tracked job status record."""
        with self._lock:
            if job_id not in self._jobs:
                raise KeyError(f"Unknown job_id: {job_id!r}")
            return dict(self._jobs[job_id])


DEFAULT_JOB_MANAGER = JobManager()
