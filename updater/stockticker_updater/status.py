"""status.json: the updater's progress, read (never written) by the unprivileged app.

Contract: {"state", "version", "message", "request_id"}, always all four keys. The app only
trusts a status whose request_id equals the one in its request.json.
"""

from __future__ import annotations

from pathlib import Path

from .fsutil import atomic_write_json

STATES = ("downloading", "verifying", "installing", "switching", "waiting_health", "done", "failed", "rolled_back")
TERMINAL = frozenset({"done", "failed", "rolled_back"})


def write(update_dir: Path, state: str, version: str | None = None, message: str = "",
          request_id: str | None = None) -> None:
    """Atomic (temp + fsync + rename + dir fsync in update_dir). Raises OSError on failure; never
    creates update_dir (it is owned by the app user)."""
    if state not in STATES:
        raise ValueError(f"unknown state {state!r}")
    atomic_write_json(
        Path(update_dir) / "status.json",
        {"state": state, "version": version, "message": message, "request_id": request_id},
    )
