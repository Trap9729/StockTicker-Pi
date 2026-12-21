"""Crash-safe file primitives (same pattern as the app's atomic.py, duplicated on purpose).

The Pi loses power without warning: a file written here is either the old or the new content.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


def fsync_dir(directory: Path) -> None:
    """Make a rename/creation/removal inside `directory` durable. Windows (dev PC) cannot."""
    if os.name == "nt":
        return
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write_bytes(path: Path, data: bytes, mode: int = 0o644) -> None:
    """tmp (same dir) → fsync → chmod → rename → fsync dir. Never creates the parent directory:
    /data/update belongs to the app user and root must not create or re-own it."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)  # mkstemp creates 0600; the app user must be able to read status.json
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    fsync_dir(path.parent)


def atomic_write_json(path: Path, obj: Any, mode: int = 0o644) -> None:
    atomic_write_bytes(path, json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8"), mode)


def sync_all() -> None:
    """Flush every dirty page (unpacked files, the freshly built venv) before marking a release
    complete: a marker must never be durable before the files it vouches for."""
    if hasattr(os, "sync"):
        os.sync()
