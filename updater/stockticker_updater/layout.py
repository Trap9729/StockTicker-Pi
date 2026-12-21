"""On-disk layout of the app under /data/app.

    /data/app/releases/<v>/          one version each: code + its own venv
    /data/app/releases/<v>/venv/.complete   written last, after everything is on disk
    /data/app/releases/<v>.partial/  being unpacked; never used, removed by cleanup_partials
    /data/app/releases/.trash-<v>-*  being deleted; removed by cleanup_partials
    /data/app/current -> releases/<v>   switched in one atomic rename
    /data/app/pending.json           {"new", "previous", "started", "request_id"} while a new
                                     version is on trial; drives recovery at boot. Gets an
                                     "outcome" {"state","version","message"} once decided,
                                     before status.json is written and pending.json cleared
    /data/app/.lock                  flock: one updater at a time

A release directory without venv/.complete is treated as partial: it is never switched to and
is cleaned up, unless it is the running version or named in pending.json.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Protocol

from .fsutil import atomic_write_bytes, atomic_write_json, fsync_dir, sync_all
from .versions import is_newer, parse_version

MARKER = Path("venv") / ".complete"


class LinkOps(Protocol):
    def read(self, link: Path) -> str | None: ...
    def replace(self, link: Path, target: str) -> None: ...


class SymlinkOps:
    """The real thing: `current` is a symlink, replaced atomically via rename(2)."""

    def read(self, link: Path) -> str | None:
        try:
            return os.readlink(link)
        except OSError:
            return None

    def replace(self, link: Path, target: str) -> None:
        link = Path(link)
        tmp = link.with_name(link.name + ".tmp")
        if os.path.lexists(tmp):  # left behind by a power cut mid-switch
            os.unlink(tmp)
        os.symlink(target, tmp)
        os.replace(tmp, link)  # rename(2): readers see the old or the new target, never neither
        fsync_dir(link.parent)


class AppLayout:
    def __init__(self, root: Path = Path("/data/app"), links: LinkOps | None = None) -> None:
        self.root = Path(root)
        self.releases = self.root / "releases"
        self.current = self.root / "current"
        self.pending_file = self.root / "pending.json"
        self.lock_file = self.root / ".lock"
        self._links: LinkOps = links or SymlinkOps()

    # --- naming -------------------------------------------------------------------------------
    def release_dir(self, version: str) -> Path:
        if parse_version(version) is None:
            raise ValueError(f"invalid version {version!r}")
        return self.releases / version

    def partial_dir(self, version: str) -> Path:
        return self.releases / (self.release_dir(version).name + ".partial")

    def versions(self) -> list[str]:
        if not self.releases.is_dir():
            return []
        return [p.name for p in self.releases.iterdir()
                if parse_version(p.name) is not None and p.is_dir() and not p.is_symlink()]

    # --- state --------------------------------------------------------------------------------
    def active_version(self) -> str | None:
        """The version `current` points at (whether or not that directory still exists)."""
        target = self._links.read(self.current)
        if not target:
            return None
        name = PurePosixPath(target.replace("\\", "/")).name
        return name if parse_version(name) is not None else None

    def is_complete(self, version: str) -> bool:
        return (self.release_dir(version) / MARKER).is_file()

    def promote(self, version: str) -> None:
        """releases/<v>.partial → releases/<v> (still incomplete until mark_complete)."""
        os.replace(self.partial_dir(version), self.release_dir(version))
        fsync_dir(self.releases)

    def mark_complete(self, version: str) -> None:
        sync_all()  # every unpacked/installed file durable before the marker that vouches for them
        atomic_write_bytes(self.release_dir(version) / MARKER, version.encode("ascii"))

    def switch_to(self, version: str, *, require_complete: bool = True) -> None:
        """Point `current` at releases/<version> atomically and durably.

        Refuses an unbuilt release. Rollback passes require_complete=False: the previous version
        was running a minute ago, so a lost marker must not stop us from going back to it.
        """
        d = self.release_dir(version)
        if require_complete and not self.is_complete(version):
            raise RuntimeError(f"release {version} is not complete")
        if not d.is_dir():
            raise RuntimeError(f"release {version} does not exist")
        self._links.replace(self.current, f"releases/{version}")  # relative target

    # --- pending.json -------------------------------------------------------------------------
    def read_pending(self) -> dict | None:
        """None when there is no trial in progress; ValueError when the file is unreadable garbage."""
        try:
            raw = self.pending_file.read_bytes()
        except FileNotFoundError:
            return None
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError as e:
            raise ValueError(f"pending.json is not valid JSON: {e}") from e
        if not isinstance(data, dict):
            raise ValueError("pending.json is not an object")
        return data

    def write_pending(self, data: dict) -> None:
        atomic_write_json(self.pending_file, data)

    def clear_pending(self) -> None:
        try:
            os.unlink(self.pending_file)
        except FileNotFoundError:
            return
        fsync_dir(self.root)

    def protected(self) -> set[str]:
        """Versions that must never be deleted: the running one and both sides of a trial."""
        keep = {v for v in [self.active_version()] if v}
        try:
            pending = self.read_pending() or {}
        except (ValueError, OSError):
            pending = {}
        for key in ("new", "previous"):
            if parse_version(pending.get(key)) is not None:
                keep.add(pending[key])
        return keep

    # --- deletion -----------------------------------------------------------------------------
    def remove_release(self, version: str) -> None:
        """Atomically take releases/<v> away (rename to .trash-*), then delete it.

        A power cut during the slow delete leaves only a .trash-* directory, never a half-deleted
        releases/<v> that still carries its .complete marker.
        """
        if version == self.active_version():
            raise RuntimeError(f"refusing to remove the running release {version}")
        d = self.release_dir(version)
        if not os.path.lexists(d):
            return
        trash = self.releases / f".trash-{version}-{uuid.uuid4().hex[:8]}"
        os.replace(d, trash)
        fsync_dir(self.releases)
        shutil.rmtree(trash)

    def cleanup_partials(self) -> None:
        """Remove what an interrupted install or delete left behind (never current or pending)."""
        tmp = self.root / "current.tmp"
        if os.path.lexists(tmp):
            os.unlink(tmp)
        if not self.releases.is_dir():
            return
        keep = self.protected()
        for entry in list(self.releases.iterdir()):
            name = entry.name
            if name.endswith(".partial") or name.startswith(".trash-"):
                _remove_path(entry)
            elif parse_version(name) is not None and name not in keep and not self.is_complete(name):
                self.remove_release(name)

    def remove_unverified_newer(self) -> None:
        """Remove releases newer than the running one that pending.json does not name.

        Such a release was built (maybe even marked complete) but never switched to and verified,
        e.g. a power cut between .complete and pending.json. Left alone, prune() would keep it as
        "newest" and drop the known-good previous version. Skipped while `current` is dangling:
        then the releases on disk are the only fallback.
        """
        active = self.active_version()
        if active is None or not self.release_dir(active).is_dir():
            return
        keep = self.protected()
        for v in self.versions():
            if v not in keep and is_newer(v, active):
                self.remove_release(v)

    def prune(self, keep: int = 2) -> None:
        """Keep the `keep` newest complete releases plus current and anything named in pending.json."""
        complete = sorted((v for v in self.versions() if self.is_complete(v)), key=parse_version, reverse=True)
        keepers = set(complete[:keep]) | self.protected()
        for v in complete:
            if v not in keepers:
                self.remove_release(v)


def _remove_path(p: Path) -> None:
    if p.is_dir() and not p.is_symlink():
        shutil.rmtree(p)
    else:
        os.unlink(p)


@contextlib.contextmanager
def exclusive_lock(path: Path) -> Iterator[bool]:
    """Non-blocking exclusive lock. Yields False (and touches nothing) if another updater holds it."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            _lock(fd)
        except OSError:
            locked = False
        else:
            locked = True
        try:
            yield locked
        finally:
            if locked:
                _unlock(fd)
    finally:
        os.close(fd)


if os.name == "nt":  # dev PC only: emulate flock with a byte-range lock
    import msvcrt

    def _lock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _lock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)
