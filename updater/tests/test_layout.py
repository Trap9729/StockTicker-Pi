import json
import os

import pytest
from conftest import needs_symlinks

from stockticker_updater.layout import AppLayout, exclusive_lock


@needs_symlinks
def test_switch_is_atomic_and_points_to_release(env):
    env.add_release("0.1.0")
    env.add_release("0.2.0")
    lay = AppLayout(env.cfg.app_root)  # real symlinks
    lay.switch_to("0.1.0")
    assert os.path.islink(lay.current)
    assert os.readlink(lay.current) == "releases/0.1.0"  # relative: survives a remount elsewhere
    lay.switch_to("0.2.0")
    assert os.readlink(lay.current) == "releases/0.2.0"
    assert lay.active_version() == "0.2.0"
    assert (lay.current / "VERSION").read_text().strip() == "0.2.0"
    assert not os.path.lexists(lay.root / "current.tmp")


@needs_symlinks
def test_switch_replaces_stale_tmp_link(env):
    env.add_release("0.1.0")
    lay = AppLayout(env.cfg.app_root)
    os.symlink("releases/nowhere", lay.root / "current.tmp")  # left by a power cut mid-switch
    lay.switch_to("0.1.0")
    assert lay.active_version() == "0.1.0"


@needs_symlinks
def test_cleanup_removes_stale_tmp_link(env):
    env.add_release("0.1.0")
    lay = AppLayout(env.cfg.app_root)
    lay.switch_to("0.1.0")
    os.symlink("releases/0.1.0", lay.root / "current.tmp")
    lay.cleanup_partials()
    assert not os.path.lexists(lay.root / "current.tmp")
    assert lay.active_version() == "0.1.0"


def test_active_version_none_without_current(env):
    assert env.layout.active_version() is None


def test_switch_refuses_unbuilt_release(env):
    env.add_release("0.1.0")
    env.set_current("0.1.0")
    env.add_release("0.2.0", complete=False)
    with pytest.raises(RuntimeError):
        env.layout.switch_to("0.2.0")
    assert env.layout.active_version() == "0.1.0"


def test_switch_rejects_bad_version(env):
    with pytest.raises(ValueError):
        env.layout.switch_to("../etc")


def test_partials_cleaned(env):
    env.add_release("0.1.0")
    env.set_current("0.1.0")
    rel = env.cfg.app_root / "releases"
    (rel / "0.2.0.partial" / "backend").mkdir(parents=True)  # power cut while unpacking
    env.add_release("0.3.0", complete=False)  # power cut while building the venv
    (rel / ".trash-0.0.9-1" / "venv").mkdir(parents=True)  # power cut while deleting
    env.layout.cleanup_partials()
    assert env.release_names() == ["0.1.0"]


def test_cleanup_never_touches_current_or_pending_even_if_unmarked(env):
    env.add_release("0.1.0", complete=False)  # marker lost somehow: still the running app
    env.set_current("0.1.0")
    env.add_release("0.2.0", complete=False)
    env.layout.write_pending({"new": "0.2.0", "previous": "0.1.0", "started": 1, "request_id": "x"})
    env.layout.cleanup_partials()
    assert env.release_names() == ["0.1.0", "0.2.0"]


def test_cleanup_leaves_unknown_entries(env):
    env.add_release("0.1.0")
    env.set_current("0.1.0")
    (env.cfg.app_root / "releases" / "notes").mkdir()
    env.layout.cleanup_partials()
    assert env.release_names() == ["0.1.0", "notes"]


def test_prune_keeps_two_newest_and_current(env):
    for v in ("0.1.0", "0.2.0", "0.10.0", "0.3.0"):
        env.add_release(v)
    env.set_current("0.1.0")  # e.g. after a rollback: current is not among the newest
    env.layout.prune(keep=2)
    assert env.release_names() == ["0.1.0", "0.10.0", "0.3.0"]  # numeric, not string, ordering


def test_prune_keeps_pending_versions(env):
    for v in ("0.1.0", "0.2.0", "0.3.0", "0.4.0"):
        env.add_release(v)
    env.set_current("0.4.0")
    env.layout.write_pending({"new": "0.4.0", "previous": "0.1.0", "started": 1, "request_id": "x"})
    env.layout.prune(keep=2)
    assert env.release_names() == ["0.1.0", "0.3.0", "0.4.0"]


def test_remove_release_refuses_active(env):
    env.add_release("0.1.0")
    env.set_current("0.1.0")
    with pytest.raises(RuntimeError):
        env.layout.remove_release("0.1.0")
    assert env.release_names() == ["0.1.0"]


def test_remove_release_is_atomic_rename_then_delete(env, monkeypatch):
    import shutil

    env.add_release("0.1.0")
    env.add_release("0.2.0")
    env.set_current("0.1.0")
    monkeypatch.setattr(shutil, "rmtree", lambda *a, **k: (_ for _ in ()).throw(OSError("power cut")))
    with pytest.raises(OSError):
        env.layout.remove_release("0.2.0")
    names = env.release_names()
    assert "0.2.0" not in names  # gone from its name in one step, before the slow delete
    assert any(n.startswith(".trash-0.2.0") for n in names)
    monkeypatch.undo()
    env.layout.cleanup_partials()
    assert env.release_names() == ["0.1.0"]


def test_pending_roundtrip_and_clear(env):
    lay = env.layout
    lay.root.mkdir(parents=True)
    assert lay.read_pending() is None
    lay.write_pending({"new": "0.2.0", "previous": "0.1.0", "started": 5, "request_id": "r"})
    assert json.loads(lay.pending_file.read_text())["new"] == "0.2.0"
    assert lay.read_pending()["previous"] == "0.1.0"
    lay.clear_pending()
    assert lay.read_pending() is None
    lay.clear_pending()  # idempotent


def test_pending_garbage_raises_value_error(env):
    env.cfg.app_root.mkdir(parents=True)
    env.layout.pending_file.write_text("{not json")
    with pytest.raises(ValueError):
        env.layout.read_pending()


def test_lock_is_exclusive(tmp_path):
    p = tmp_path / ".lock"
    with exclusive_lock(p) as first:
        assert first
        with exclusive_lock(p) as second:
            assert not second
    with exclusive_lock(p) as again:
        assert again
