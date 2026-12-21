"""Crash-safe file primitives (same pattern as the app's atomic.py, duplicated on purpose).

The Pi loses power without warning: a file written here is either the old or the new content.
"""

from __future__ import annotations

import json
import os
import stat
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
            # mkstemp creates 0600; the app user must be able to read status.json. Set the mode on
            # the fd, never by path: /data/update is app-writable, and a path-based chmod as root
            # would follow a symlink the app swapped in for the temp name.
            if hasattr(os, "fchmod"):  # POSIX; Windows (dev PC) has no POSIX modes anyway
                os.fchmod(f.fileno(), mode)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)  # rename(2) acts on the name itself, never follows a symlink
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    fsync_dir(path.parent)


def atomic_write_json(path: Path, obj: Any, mode: int = 0o644) -> None:
    atomic_write_bytes(path, json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8"), mode)


SMALL_FILE_LIMIT = 64 * 1024


def read_small_file(path: Path, limit: int = SMALL_FILE_LIMIT) -> bytes | None:
    """Read a file the unprivileged app controls (request.json, status.json, the health file).

    As root, never follow a symlink (O_NOFOLLOW), never block on a FIFO (O_NONBLOCK), accept only
    a regular file (fstat) and read at most `limit` bytes. Anything else is treated as missing,
    so the app user cannot hang or exhaust the updater, boot recovery included.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
            return None
        chunks: list[bytes] = []
        total = 0
        while total <= limit:
            chunk = os.read(fd, limit + 1 - total)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        return None if total > limit else b"".join(chunks)
    except OSError:
        return None
    finally:
        os.close(fd)


def sync_all() -> None:
    """Flush every dirty page (unpacked files, the freshly built venv) before marking a release
    complete: a marker must never be durable before the files it vouches for."""
    if hasattr(os, "sync"):
        os.sync()
