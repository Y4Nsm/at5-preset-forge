"""Shared daemon connection helper with stale-state recovery and cold VST3 boot verification."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from at5_forge.vst3.daemon import DaemonClient, DaemonServer


def connect_or_spawn_daemon(
    *,
    state_dir: Path,
    use_mock: bool,
    vst3_override: Path | None = None,
    default_vst3_path: Path | None = None,
    max_reloads: int = 25,
) -> tuple[DaemonClient, DaemonServer | None]:
    """Reuse a healthy daemon from state_dir/daemon.json or clean stale state and spawn ephemeral."""
    state_file = state_dir / "daemon.json"
    if state_file.is_file() and not use_mock and vst3_override is None:
        try:
            client = DaemonClient.from_state_dir(state_dir, timeout=3.0)
            health = client.health()
            if health.get("ok"):
                client.timeout = 120.0
                return client, None
        except Exception:
            pass
        state_file.unlink(missing_ok=True)

    backend = "mock" if use_mock else "vst3"
    vst3_path = None if use_mock else (vst3_override or default_vst3_path)
    srv = DaemonServer(
        backend=backend,
        vst3_path=vst3_path,
        max_reloads=max_reloads,
        state_dir=None,
    )
    srv.start()
    return srv.client(), srv


def verify_cold_vst3_boot(vst3_path: Path | None, *, use_mock: bool = False) -> dict[str, Any]:
    """Spawn an isolated cold worker to confirm plugin initialization succeeds without crashing."""
    srv = DaemonServer(
        backend="mock" if use_mock else "vst3",
        vst3_path=None if use_mock else vst3_path,
        max_reloads=5,
        state_dir=None,
    )
    srv.start()
    try:
        health = srv.client().health()
        if not health.get("ok"):
            raise RuntimeError(f"Cold boot health check failed: {health}")
        return health
    finally:
        srv.stop()
