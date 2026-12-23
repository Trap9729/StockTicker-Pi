"""Shared fakes: every test runs in tmp dirs, without network, systemd or real sleeping."""

from __future__ import annotations

import io
import json
import os
import tarfile
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from stockticker_updater import layout as layout_mod
from stockticker_updater.fsutil import atomic_write_bytes
from stockticker_updater.main import Config, Deps

REPO = "owner/StockTicker-Pi"


def _symlinks_work() -> bool:
    d = tempfile.mkdtemp()
    try:
        os.mkdir(os.path.join(d, "a"))
        os.symlink("a", os.path.join(d, "l"), target_is_directory=True)
        os.symlink("a", os.path.join(d, "m"), target_is_directory=True)
        os.replace(os.path.join(d, "m"), os.path.join(d, "l"))
        return True
    except (OSError, NotImplementedError):
        return False


SYMLINKS = _symlinks_work()
needs_symlinks = pytest.mark.skipif(
    not SYMLINKS,
    reason="os.symlink needs privileges on this Windows machine; real-symlink tests must run on the Pi (Linux)",
)


class FileLinkOps:
    """Test-only stand-in for the `current` symlink on Windows: a regular file holding the target.

    Lets every update/rollback flow run on the dev PC. On Linux the real SymlinkOps are used.
    """

    def read(self, link: Path) -> str | None:
        try:
            return Path(link).read_text("utf-8")
        except OSError:
            return None

    def replace(self, link: Path, target: str) -> None:
        atomic_write_bytes(Path(link), target.encode("utf-8"))


def link_ops():
    return None if SYMLINKS else FileLinkOps()


def _add(tf: tarfile.TarFile, name: str, data: bytes | None = None, *, kind: bytes = tarfile.REGTYPE,
         linkname: str = "", mode: int = 0o644) -> None:
    info = tarfile.TarInfo(name)
    info.type = kind
    info.mode = mode
    info.mtime = 1_700_000_000
    info.linkname = linkname
    if kind == tarfile.REGTYPE:
        data = data or b""
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    else:
        if kind == tarfile.DIRTYPE:
            info.mode = 0o755
        tf.addfile(info)


def make_tarball(version: str = "0.3.0", deploy_level: int = 1, *, version_file: str | None = None,
                 extra: list[tuple] | None = None, skip: set[str] = frozenset()) -> bytes:
    """The app's files at the top level, as release.repack() produces. `extra` adds (name, data, kind, linkname)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        entries = [
            ("VERSION", (version_file if version_file is not None else version + "\n").encode()),
            ("release.json", json.dumps({"deploy_level": deploy_level}).encode()),
            ("requirements.lock", b"fastapi==0.0.0 \\\n    --hash=sha256:00\n"),
        ]
        for name, data in entries:
            if name not in skip:
                _add(tf, name, data)
        if "backend" not in skip:
            _add(tf, "backend", kind=tarfile.DIRTYPE)
            _add(tf, "backend/pyproject.toml", b"[project]\nname='stockticker'\n")
            _add(tf, "backend/stockticker", kind=tarfile.DIRTYPE)
            _add(tf, "backend/stockticker/__init__.py", b"")
        if "frontend" not in skip:
            _add(tf, "frontend", kind=tarfile.DIRTYPE)
            _add(tf, "frontend/index.html", b"<!doctype html>")
            _add(tf, "frontend/run.sh", b"#!/bin/sh\n", mode=0o755)
        for item in extra or []:
            name, data, kind, linkname = (tuple(item) + (tarfile.REGTYPE, "")[len(item) - 2:])
            _add(tf, name, data, kind=kind, linkname=linkname)
    return buf.getvalue()


def as_archive(tar: bytes, root: str = "StockTicker-Pi-main") -> bytes:
    """`tar` the way GitHub serves a branch: under one directory, next to the rest of the repo."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=io.BytesIO(tar)) as src, tarfile.open(
            fileobj=buf, mode="w:gz", format=tarfile.PAX_FORMAT, pax_headers={"comment": "0" * 40}) as dst:
        _add(dst, root, kind=tarfile.DIRTYPE)
        _add(dst, f"{root}/README.md", b"x")
        _add(dst, f"{root}/deploy/install.sh", b"x")
        for m in src.getmembers():
            data = src.extractfile(m).read() if m.isreg() else None
            _add(dst, f"{root}/{m.name}", data, kind=m.type, linkname=m.linkname, mode=m.mode)
    return buf.getvalue()


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@dataclass
class Env:
    """A fake device: /data/app, /data/update and /run/stockticker under tmp_path, fake systemd + HTTP."""

    root: Path
    cfg: Config
    clock: FakeClock = field(default_factory=FakeClock)
    calls: list = field(default_factory=list)
    cwds: list = field(default_factory=list)  # (args, cwd) for every run()
    files: dict = field(default_factory=dict)
    http_errors: dict = field(default_factory=dict)
    fail_cmd: str | None = None  # substring of an arg that makes run() return 1
    restart_rc: int = 0
    restart_rcs: list = field(default_factory=list)  # per-restart return codes, overrides restart_rc
    healthy: set = field(default_factory=set)  # versions whose app writes the health file
    health_plan: list = field(default_factory=list)  # [(seconds after restart, content)]
    _restart_at: float | None = None
    sleeps: list = field(default_factory=list)
    on_run: object = None

    @property
    def layout(self):
        return layout_mod.AppLayout(self.cfg.app_root, link_ops())

    @property
    def health_file(self) -> Path:
        return self.cfg.run_dir / "healthy"

    # --- fakes ---------------------------------------------------------------------------
    def http_get(self, url: str) -> bytes:
        self.calls.append(("GET", url))
        if url in self.http_errors:
            raise self.http_errors[url]
        if url not in self.files:
            raise OSError(f"404 {url}")
        return self.files[url]

    def run(self, args: list[str], cwd: str | None = None):
        self.calls.append(list(args))
        self.cwds.append((list(args), cwd))
        if self.on_run:
            self.on_run(list(args))
        if self.fail_cmd and any(self.fail_cmd in a for a in args):
            return 1, "", "boom"
        if args[:2] == ["systemctl", "restart"]:
            rc = self.restart_rcs.pop(0) if self.restart_rcs else self.restart_rc
            # A restart wipes RuntimeDirectory= (the health file) and starts whatever `current` is.
            self.health_file.unlink(missing_ok=True)
            self._restart_at = self.clock.t
            if rc == 0:
                self._tick()
            return rc, "", ""
        if args[:3] == ["python3", "-m", "venv"]:
            (Path(args[3]) / "bin").mkdir(parents=True)
            return 0, "", ""
        return 0, "", ""

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.clock.t += s
        self._tick()

    def _tick(self) -> None:
        if self._restart_at is None:
            return
        elapsed = self.clock.t - self._restart_at
        active = self.layout.active_version()
        content = None
        if self.health_plan:
            for at, c in self.health_plan:
                if elapsed >= at:
                    content = c
        elif active in self.healthy:
            content = active
        if content is not None:
            self.health_file.parent.mkdir(parents=True, exist_ok=True)
            self.health_file.write_text(content, "utf-8")

    def app_started(self) -> None:
        """Boot: the app unit starts before verify-pending (health plan timing starts now)."""
        self._restart_at = self.clock.t
        self._tick()

    def deps(self, deploy_level: int = 1) -> Deps:
        return Deps(
            http_get=self.http_get, run=self.run, sleep=self.sleep, clock=self.clock,
            deploy_level=deploy_level, wall_clock=lambda: 1_766_000_000.0,
            links=link_ops(),
        )

    # --- device state helpers -------------------------------------------------------------
    def add_release(self, version: str, complete: bool = True) -> Path:
        d = self.cfg.app_root / "releases" / version
        (d / "venv" / "bin").mkdir(parents=True, exist_ok=True)
        (d / "VERSION").write_text(version + "\n", "utf-8")
        if complete:
            (d / "venv" / ".complete").write_text(version, "utf-8")
        return d

    def set_current(self, version: str) -> None:
        self.layout._links.replace(self.layout.current, f"releases/{version}")

    def publish(self, version: str = "0.3.0", tar: bytes | None = None, **kw) -> None:
        """Make `version` what the main branch holds."""
        tar = tar if tar is not None else make_tarball(version, **kw)
        self.files[f"https://github.com/{REPO}/archive/refs/heads/main.tar.gz"] = as_archive(tar)

    def request(self, version: str = "0.3.0", request_id: str = "abc123") -> None:
        self.cfg.update_dir.mkdir(parents=True, exist_ok=True)
        (self.cfg.update_dir / "request.json").write_text(
            json.dumps({"version": version, "request_id": request_id, "requested_at": 1_766_000_000}), "utf-8"
        )

    def status(self) -> dict | None:
        try:
            return json.loads((self.cfg.update_dir / "status.json").read_text("utf-8"))
        except FileNotFoundError:
            return None

    def restarts(self) -> int:
        return sum(1 for c in self.calls if c[:2] == ["systemctl", "restart"])

    def release_names(self) -> list[str]:
        return sorted(p.name for p in (self.cfg.app_root / "releases").iterdir())


@pytest.fixture
def env(tmp_path: Path) -> Env:
    cfg = Config(
        repo=REPO,
        app_root=tmp_path / "data" / "app",
        update_dir=tmp_path / "data" / "update",
        run_dir=tmp_path / "run" / "stockticker",
    )
    e = Env(root=tmp_path, cfg=cfg)
    cfg.update_dir.mkdir(parents=True)
    return e


@pytest.fixture
def states(monkeypatch) -> list:
    """Every status.json write, in order, as (state, version, message, request_id)."""
    from stockticker_updater import status as status_mod

    seen: list = []
    real = status_mod.write

    def recording(update_dir, state, version=None, message="", request_id=None):
        seen.append((state, version, message, request_id))
        real(update_dir, state, version, message, request_id)

    monkeypatch.setattr(status_mod, "write", recording)
    return seen
