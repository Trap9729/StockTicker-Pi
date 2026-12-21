"""Review round 1: the app-owned dirs are a trust boundary, and crash windows between steps."""

import json
import os
import time

import pytest
from conftest import needs_symlinks

from stockticker_updater import fsutil, main, status
from stockticker_updater.layout import AppLayout

posix_only = pytest.mark.skipif(os.name == "nt", reason="FIFOs/POSIX modes: runs on the Pi")


class PowerCut(BaseException):
    """Not an Exception: nothing in the updater catches it, like pulling the plug."""


def _device(env, versions=("0.1.0", "0.2.0"), current="0.2.0"):
    for v in versions:
        env.add_release(v)
    env.set_current(current)


# --- 1. modes are set via the fd, never by path, in app-writable dirs ---------------------------

def test_status_mode_is_set_via_fd_not_by_path(tmp_path, monkeypatch):
    def no_path_chmod(*a, **k):
        raise AssertionError("os.chmod by path in an app-writable dir follows a swapped-in symlink")

    monkeypatch.setattr(os, "chmod", no_path_chmod)
    status.write(tmp_path, "downloading", "0.3.0", request_id="r")
    if os.name != "nt":
        assert os.stat(tmp_path / "status.json").st_mode & 0o777 == 0o644


# --- 2. app-controlled files are read safely ---------------------------------------------------

def test_read_small_file_regular(tmp_path):
    (tmp_path / "f").write_bytes(b"0.3.0")
    assert fsutil.read_small_file(tmp_path / "f") == b"0.3.0"


def test_read_small_file_rejects_missing_dir_and_oversized(tmp_path):
    assert fsutil.read_small_file(tmp_path / "missing") is None
    assert fsutil.read_small_file(tmp_path) is None
    (tmp_path / "big").write_bytes(b" " * (64 * 1024 + 1))
    assert fsutil.read_small_file(tmp_path / "big") is None
    (tmp_path / "edge").write_bytes(b" " * (64 * 1024))
    assert fsutil.read_small_file(tmp_path / "edge") is not None


@needs_symlinks
def test_read_small_file_does_not_follow_symlinks(tmp_path):
    (tmp_path / "real").write_bytes(b"{}")
    os.symlink(tmp_path / "real", tmp_path / "link")
    assert fsutil.read_small_file(tmp_path / "link") is None


@posix_only
def test_read_small_file_does_not_block_on_a_fifo(tmp_path):
    os.mkfifo(tmp_path / "fifo")
    t = time.monotonic()
    assert fsutil.read_small_file(tmp_path / "fifo") is None
    assert time.monotonic() - t < 2


def test_oversized_request_is_ignored(env):
    _device(env)
    body = json.dumps({"version": "0.3.0", "request_id": "r1", "requested_at": 1}) + " " * (70 * 1024)
    (env.cfg.update_dir / "request.json").write_text(body)
    assert main.install(env.cfg, env.deps()) == 0
    assert env.status() is None and env.calls == []


@needs_symlinks
def test_symlinked_request_is_ignored(env, tmp_path):
    _device(env)
    real = tmp_path / "elsewhere.json"
    real.write_text(json.dumps({"version": "0.3.0", "request_id": "r1", "requested_at": 1}))
    os.symlink(real, env.cfg.update_dir / "request.json")
    assert main.install(env.cfg, env.deps()) == 0
    assert env.status() is None and env.calls == []


@posix_only
def test_fifo_request_and_status_do_not_hang_install_or_boot(env):
    _device(env)
    os.mkfifo(env.cfg.update_dir / "request.json")
    os.mkfifo(env.cfg.update_dir / "status.json")
    assert main.install(env.cfg, env.deps()) == 0
    assert main.verify_pending(env.cfg, env.deps()) == 0


@needs_symlinks
def test_symlinked_health_file_does_not_count(env, tmp_path):
    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    forged = tmp_path / "forged"
    forged.write_text("0.3.0")
    orig = env.run

    def run(args, cwd=None):  # after each restart the app user plants a symlink as the health file
        rc = orig(args, cwd)
        if args[:2] == ["systemctl", "restart"] and not os.path.lexists(env.health_file):
            env.health_file.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(forged, env.health_file)
        return rc

    deps = env.deps()
    deps.run = run
    assert main.install(env.cfg, deps) == 1
    assert env.status()["state"] == "rolled_back"


# --- 3. terminal status before clearing pending; boot keeps it -----------------------------------

def _cut_on_clear_pending(monkeypatch):
    def cut(self):
        raise PowerCut()

    monkeypatch.setattr(AppLayout, "clear_pending", cut)


def test_power_cut_after_done_status_keeps_done_at_boot(env, monkeypatch):
    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    env.healthy = {"0.3.0"}
    _cut_on_clear_pending(monkeypatch)
    with pytest.raises(PowerCut):
        main.install(env.cfg, env.deps())
    monkeypatch.undo()
    done = {"state": "done", "version": "0.3.0", "message": "", "request_id": "r1"}
    assert env.status() == done  # written before pending.json is cleared
    assert env.layout.read_pending() is not None
    env.healthy = set()  # whatever happens after the reboot, the decision was already made
    restarts = env.restarts()
    assert main.verify_pending(env.cfg, env.deps()) == 0
    assert env.status() == done
    assert env.layout.active_version() == "0.3.0"
    assert env.layout.read_pending() is None
    assert env.restarts() == restarts


def test_power_cut_after_rolled_back_status_keeps_it_at_boot(env, monkeypatch):
    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    _cut_on_clear_pending(monkeypatch)
    with pytest.raises(PowerCut):
        main.install(env.cfg, env.deps())
    monkeypatch.undo()
    st = env.status()
    assert st["state"] == "rolled_back" and st["version"] == "0.2.0"
    restarts = env.restarts()
    assert main.verify_pending(env.cfg, env.deps()) == 1
    assert env.status() == st
    assert env.layout.active_version() == "0.2.0"
    assert not (env.cfg.app_root / "releases" / "0.3.0").exists()
    assert env.layout.read_pending() is None
    assert env.restarts() == restarts


def test_power_cut_before_done_status_is_written_at_boot(env, monkeypatch):
    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    env.healthy = {"0.3.0"}
    real = status.write

    def cut_on_done(update_dir, state, *a, **k):
        if state == "done":
            raise PowerCut()
        return real(update_dir, state, *a, **k)

    monkeypatch.setattr(status, "write", cut_on_done)
    with pytest.raises(PowerCut):
        main.install(env.cfg, env.deps())
    monkeypatch.undo()
    assert env.status()["state"] == "waiting_health"
    env.healthy = set()
    assert main.verify_pending(env.cfg, env.deps()) == 0
    assert env.status() == {"state": "done", "version": "0.3.0", "message": "", "request_id": "r1"}
    assert env.layout.active_version() == "0.3.0"


# --- 4. complete but never-verified releases ---------------------------------------------------

def test_unverified_newer_release_is_removed_at_install_start(env):
    _device(env)
    env.add_release("0.4.0")  # complete, but power cut before pending.json: never ran
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    env.healthy = {"0.3.0"}
    assert main.install(env.cfg, env.deps()) == 0
    assert env.release_names() == ["0.2.0", "0.3.0"]  # the known-good previous survives prune


def test_verify_pending_removes_unverified_newer_release(env):
    _device(env)
    env.add_release("0.3.0")
    main.verify_pending(env.cfg, env.deps())
    assert env.release_names() == ["0.1.0", "0.2.0"]
    assert env.layout.active_version() == "0.2.0"


def test_dangling_current_keeps_fallback_releases(env):
    _device(env)
    env.layout._links.replace(env.layout.current, "releases/0.0.1")  # missing, older than all
    main.verify_pending(env.cfg, env.deps())
    assert env.layout.active_version() == "0.2.0"
    assert env.release_names() == ["0.1.0", "0.2.0"]
