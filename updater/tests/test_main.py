import json
import os

import pytest
from conftest import keypair, make_tarball

from stockticker_updater import main, status
from stockticker_updater.layout import exclusive_lock

ORDER = ["downloading", "verifying", "installing", "switching", "waiting_health"]


def _device(env, versions=("0.1.0", "0.2.0"), current="0.2.0"):
    for v in versions:
        env.add_release(v)
    env.set_current(current)


def _no_partials(env):
    return [n for n in env.release_names() if n.endswith(".partial") or n.startswith(".trash")]


# --- the happy path ---------------------------------------------------------------------------

def test_healthy_update_prunes_to_two(env, states):
    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    env.health_plan = [(0, ""), (3, "0.3"), (6, "0.3.0\n")]  # missing → empty → partial → full
    start = env.clock.t
    assert main.install(env.cfg, env.deps()) == 0
    assert 6 <= env.clock.t - start < 8  # kept polling through the empty and partial file
    assert env.layout.active_version() == "0.3.0"
    assert env.release_names() == ["0.2.0", "0.3.0"]
    assert env.layout.read_pending() is None
    assert [s[0] for s in states] == ORDER + ["done"]
    assert all(s[3] == "r1" for s in states)
    assert env.status() == {"state": "done", "version": "0.3.0", "message": "", "request_id": "r1"}
    assert env.restarts() == 1
    assert ["systemctl", "restart", "stockticker.service"] in env.calls
    assert (env.cfg.app_root / "releases" / "0.3.0" / "venv" / ".complete").is_file()


def test_status_downloading_is_written_before_the_download(env):
    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    env.healthy = {"0.3.0"}
    seen = []
    real_get = env.http_get

    def http_get(url):
        seen.append(env.status())
        return real_get(url)

    deps = env.deps()
    deps.http_get = http_get
    main.install(env.cfg, deps)
    assert seen[0] == {"state": "downloading", "version": "0.3.0", "message": "", "request_id": "r1"}


def test_pending_is_durable_before_the_switch(env):
    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    env.healthy = {"0.3.0"}
    at_restart = []
    env.on_run = lambda args: args[:2] == ["systemctl", "restart"] and at_restart.append(
        (env.layout.read_pending(), env.layout.active_version(), env.health_file.exists()))
    main.install(env.cfg, env.deps())
    pending, active, _ = at_restart[0]
    assert pending == {"new": "0.3.0", "previous": "0.2.0", "started": 1_766_000_000.0, "request_id": "r1"}
    assert active == "0.3.0"


def test_old_health_file_is_removed_before_switching(env, monkeypatch):
    from stockticker_updater.layout import AppLayout

    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    env.health_file.parent.mkdir(parents=True)
    env.health_file.write_text("0.3.0")  # stale/forged: must not count
    seen = []
    orig = AppLayout.switch_to

    def spy(self, version, **kw):
        seen.append((version, env.health_file.exists()))
        return orig(self, version, **kw)

    monkeypatch.setattr(AppLayout, "switch_to", spy)
    main.install(env.cfg, env.deps())
    assert seen[0] == ("0.3.0", False)


def test_update_dir_holds_only_request_and_status(env):
    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    env.healthy = {"0.3.0"}
    main.install(env.cfg, env.deps())
    assert sorted(p.name for p in env.cfg.update_dir.iterdir()) == ["request.json", "status.json"]
    if os.name != "nt":
        assert os.stat(env.cfg.update_dir / "status.json").st_mode & 0o777 == 0o644  # app user reads it


# --- interrupted / bad updates (Review Focus 5) -----------------------------------------------

def test_unhealthy_update_rolls_back(env, states):
    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    start = env.clock.t
    assert main.install(env.cfg, env.deps()) == 1
    assert env.layout.active_version() == "0.2.0"
    assert not (env.cfg.app_root / "releases" / "0.3.0").exists()
    assert _no_partials(env) == []
    assert env.status()["state"] == "rolled_back"
    assert env.status()["version"] == "0.2.0"
    assert env.status()["request_id"] == "r1"
    assert env.restarts() == 2
    assert env.layout.read_pending() is None
    assert 60 <= env.clock.t - start <= 62
    assert [s[0] for s in states] == ORDER + ["rolled_back"]


def test_health_from_old_version_does_not_count(env):
    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    env.health_plan = [(1, "0.2.0")]
    assert main.install(env.cfg, env.deps()) == 1
    assert env.status()["state"] == "rolled_back"
    assert env.layout.active_version() == "0.2.0"


def test_restart_failure_rolls_back_immediately(env, states):
    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    env.restart_rcs = [1, 0]
    env.healthy = {"0.3.0"}
    assert main.install(env.cfg, env.deps()) == 1
    assert env.layout.active_version() == "0.2.0"
    assert env.sleeps == []
    assert "waiting_health" not in [s[0] for s in states]
    assert env.status()["state"] == "rolled_back"
    assert env.restarts() == 2


def test_exception_after_switch_rolls_back(env, monkeypatch):
    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r1")

    def boom(*a, **k):
        raise main.Terminated("SIGTERM")

    monkeypatch.setattr(main, "_wait_healthy", boom)
    assert main.install(env.cfg, env.deps()) == 1
    assert env.layout.active_version() == "0.2.0"
    assert env.status()["state"] == "rolled_back"
    assert not (env.cfg.app_root / "releases" / "0.3.0").exists()


def test_failed_rollback_keeps_pending_for_boot(env, monkeypatch):
    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    import stockticker_updater.layout as lay_mod

    orig = lay_mod.AppLayout.switch_to

    def flaky(self, version, **kw):
        if version == "0.2.0":
            raise OSError("I/O error")
        return orig(self, version, **kw)

    monkeypatch.setattr(lay_mod.AppLayout, "switch_to", flaky)
    assert main.install(env.cfg, env.deps()) == 1
    st = env.status()
    assert st["state"] == "failed" and st["request_id"] == "r1" and st["message"]
    assert env.layout.read_pending()["new"] == "0.3.0"  # boot verify-pending retries
    monkeypatch.undo()
    assert main.verify_pending(env.cfg, env.deps()) == 1
    assert env.layout.active_version() == "0.2.0"
    assert env.layout.read_pending() is None


def test_bad_signature_changes_nothing(env, states):
    _device(env)
    _, other_sign = keypair()
    tar = make_tarball("0.3.0")
    env.publish("0.3.0", tar=tar, sig=other_sign(tar))
    env.request("0.3.0", "r1")
    assert main.install(env.cfg, env.deps()) == 1
    assert env.layout.active_version() == "0.2.0"
    assert env.release_names() == ["0.1.0", "0.2.0"]
    assert env.status() == {"state": "failed", "version": "0.3.0", "message": "Signaturen stämmer inte", "request_id": "r1"}
    assert [s[0] for s in states] == ["downloading", "verifying", "failed"]
    assert env.restarts() == 0


def test_download_error_mid_way(env):
    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    env.http_errors[next(u for u in env.files if u.endswith(".sig"))] = ConnectionResetError("reset")
    assert main.install(env.cfg, env.deps()) == 1
    assert env.layout.active_version() == "0.2.0"
    assert env.release_names() == ["0.1.0", "0.2.0"]
    assert env.status()["state"] == "failed"
    assert env.status()["message"] == "Kunde inte ladda ner uppdateringen"
    assert env.restarts() == 0


def test_deploy_level_too_high(env):
    _device(env)
    env.publish("0.3.0", deploy_level=2)
    env.request("0.3.0", "r1")
    assert main.install(env.cfg, env.deps(deploy_level=1)) == 1
    assert env.status()["message"] == "Kräver systemuppdatering via SSH"
    assert env.status()["state"] == "failed"
    assert env.release_names() == ["0.1.0", "0.2.0"]
    assert env.layout.active_version() == "0.2.0"


@pytest.mark.parametrize("bad", ["../../etc", "0.3", "v0.3.0", "0.3.0/../x", "", None, 3])
def test_bad_version_request(env, bad):
    _device(env)
    env.request("0.3.0", "r1")
    data = json.loads((env.cfg.update_dir / "request.json").read_text())
    data["version"] = bad
    (env.cfg.update_dir / "request.json").write_text(json.dumps(data))
    assert main.install(env.cfg, env.deps()) == 1
    assert env.status()["state"] == "failed"
    assert env.status()["message"] == "Ogiltig version"
    assert env.status()["request_id"] == "r1"
    assert not [c for c in env.calls if c[0] == "GET"]


@pytest.mark.parametrize("v", ["0.2.0", "0.1.0"])
def test_never_installs_same_or_older_version(env, v):
    _device(env)
    env.publish(v)
    env.request(v, "r1")
    assert main.install(env.cfg, env.deps()) == 1
    assert env.status()["state"] == "failed"
    assert not [c for c in env.calls if c[0] == "GET"]
    assert env.layout.active_version() == "0.2.0"


def test_package_with_wrong_version_inside(env):
    _device(env)
    env.publish("0.3.0", tar=make_tarball("0.4.0"))
    env.request("0.3.0", "r1")
    assert main.install(env.cfg, env.deps()) == 1
    assert env.status()["message"] == "Fel version i paketet"
    assert env.release_names() == ["0.1.0", "0.2.0"]


def test_build_failure_cleans_up_and_keeps_current(env):
    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    env.fail_cmd = "--require-hashes"
    assert main.install(env.cfg, env.deps()) == 1
    assert env.status()["message"] == "Installationen misslyckades"
    assert env.release_names() == ["0.1.0", "0.2.0"]
    assert env.layout.active_version() == "0.2.0"
    assert env.restarts() == 0


def test_smoke_check_failure_cleans_up_and_never_switches(env, states):
    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    env.fail_cmd = "import stockticker.main"
    assert main.install(env.cfg, env.deps()) == 1
    assert env.status() == {"state": "failed", "version": "0.3.0", "message": "Installationen misslyckades",
                            "request_id": "r1"}
    assert env.release_names() == ["0.1.0", "0.2.0"]
    assert env.layout.active_version() == "0.2.0"
    assert env.restarts() == 0
    assert "switching" not in [s[0] for s in states]
    assert env.layout.read_pending() is None


def test_build_never_pip_installs_the_backend_package(env):
    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    env.healthy = {"0.3.0"}
    main.install(env.cfg, env.deps())
    rel = env.cfg.app_root / "releases" / "0.3.0"
    pip_calls = [c for c in env.calls if c[0].endswith("pip")]
    assert len(pip_calls) == 1 and "--require-hashes" in pip_calls[0]
    assert not any("--no-deps" in c or "-e" in c for c in env.calls)
    smoke = [(a, cwd) for a, cwd in env.cwds if a[1:] == ["-c", "import stockticker.main"]]
    assert smoke == [([str(rel / "venv" / "bin" / "python"), "-c", "import stockticker.main"], str(rel / "backend"))]


def test_unexpected_error_before_switch_is_reported(env, monkeypatch):
    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    monkeypatch.setattr(main.release, "unpack", lambda *a: (_ for _ in ()).throw(RuntimeError("bug")))
    assert main.install(env.cfg, env.deps()) == 1
    assert env.status()["state"] == "failed"
    assert env.status()["request_id"] == "r1"
    assert env.release_names() == ["0.1.0", "0.2.0"]


def test_leftover_release_dir_of_same_version_is_rebuilt(env):
    _device(env)
    env.add_release("0.3.0")  # complete but never switched to (power cut before pending.json)
    (env.cfg.app_root / "releases" / "0.3.0" / "VERSION").write_text("garbage")
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    env.healthy = {"0.3.0"}
    assert main.install(env.cfg, env.deps()) == 0
    assert (env.cfg.app_root / "releases" / "0.3.0" / "VERSION").read_text().strip() == "0.3.0"


# --- request handling -------------------------------------------------------------------------

def test_no_request_does_nothing(env):
    _device(env)
    assert main.install(env.cfg, env.deps()) == 0
    assert env.status() is None
    assert env.calls == []


def test_request_already_handled_is_ignored(env):
    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    status.write(env.cfg.update_dir, "failed", "0.3.0", "x", "r1")
    before = env.status()
    assert main.install(env.cfg, env.deps()) == 0
    assert env.status() == before
    assert env.calls == []


def test_new_request_id_is_a_new_request(env):
    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r2")
    status.write(env.cfg.update_dir, "failed", "0.3.0", "x", "r1")
    env.healthy = {"0.3.0"}
    assert main.install(env.cfg, env.deps()) == 0
    assert env.status()["request_id"] == "r2"
    assert (env.cfg.update_dir / "request.json").exists()  # never deleted


@pytest.mark.parametrize("body", ["{bad json", "[]", '{"version": "0.3.0"}', '{"version": "0.3.0", "request_id": 5}',
                                  '{"version": "0.3.0", "request_id": "a/b\\n"}'])
def test_unusable_request_is_ignored(env, body):
    _device(env)
    (env.cfg.update_dir / "request.json").write_text(body)
    assert main.install(env.cfg, env.deps()) == 0
    assert env.status() is None


def test_second_invocation_exits_without_touching_anything(env):
    _device(env)
    env.publish("0.3.0")
    env.request("0.3.0", "r1")
    with exclusive_lock(env.layout.lock_file) as got:
        assert got
        assert main.install(env.cfg, env.deps()) == 0
        assert main.verify_pending(env.cfg, env.deps()) == 0
    assert env.status() is None
    assert env.calls == []


def test_install_settles_leftover_pending_first(env):
    _device(env, versions=("0.1.0", "0.2.0", "0.3.0"))
    env.layout.write_pending({"new": "0.3.0", "previous": "0.2.0", "started": 1, "request_id": "old"})
    env.publish("0.4.0")
    env.request("0.4.0", "r2")
    env.healthy = {"0.4.0"}
    assert main.install(env.cfg, env.deps()) == 0
    assert env.layout.active_version() == "0.4.0"
    assert env.release_names() == ["0.2.0", "0.4.0"]
    assert env.status()["request_id"] == "r2"


# --- boot: verify-pending ---------------------------------------------------------------------

def _pending(env, new="0.3.0", previous="0.2.0", current="0.3.0"):
    _device(env, versions=("0.1.0", "0.2.0", "0.3.0"), current=current)
    env.request(new, "r1")
    status.write(env.cfg.update_dir, "waiting_health", new, "", "r1")
    env.layout.write_pending({"new": new, "previous": previous, "started": 1, "request_id": "r1"})


def test_verify_pending_nothing_pending(env):
    _device(env)
    assert main.verify_pending(env.cfg, env.deps()) == 0
    assert env.calls == []
    assert env.status() is None


def test_verify_pending_after_power_cut_after_switch(env):
    _pending(env)
    env.health_plan = [(20, "0.3.0")]
    env.app_started()
    assert main.verify_pending(env.cfg, env.deps()) == 0
    assert env.layout.read_pending() is None
    assert env.layout.active_version() == "0.3.0"
    assert env.status() == {"state": "done", "version": "0.3.0", "message": "", "request_id": "r1"}
    assert env.restarts() == 0
    assert env.release_names() == ["0.2.0", "0.3.0"]


def test_verify_pending_after_power_cut_after_switch_unhealthy(env):
    _pending(env)
    env.app_started()
    start = env.clock.t
    assert main.verify_pending(env.cfg, env.deps()) == 1
    assert 90 <= env.clock.t - start <= 92
    assert env.layout.active_version() == "0.2.0"
    assert not (env.cfg.app_root / "releases" / "0.3.0").exists()
    assert env.layout.read_pending() is None
    st = env.status()
    assert st["state"] == "rolled_back" and st["version"] == "0.2.0" and st["request_id"] == "r1"
    assert env.restarts() == 1


def test_verify_pending_power_cut_before_switch(env):
    _pending(env, current="0.2.0")
    assert main.verify_pending(env.cfg, env.deps()) == 1
    assert env.layout.read_pending() is None
    assert not (env.cfg.app_root / "releases" / "0.3.0").exists()
    assert env.layout.active_version() == "0.2.0"
    st = env.status()
    assert st["state"] == "rolled_back" and st["version"] == "0.2.0" and st["request_id"] == "r1"
    assert env.restarts() == 0


def test_verify_pending_with_garbage_pending_clears_it(env):
    _device(env)
    env.layout.pending_file.write_text("\x00\x00garbage")
    assert main.verify_pending(env.cfg, env.deps()) == 1
    assert not env.layout.pending_file.exists()
    assert env.layout.active_version() == "0.2.0"


def test_verify_pending_finalizes_interrupted_install_status(env):
    # Power cut while downloading/installing: no pending.json yet, but status says "installing"
    # forever, which would make the app refuse every future update as busy.
    _device(env)
    env.request("0.3.0", "r1")
    status.write(env.cfg.update_dir, "installing", "0.3.0", "", "r1")
    (env.cfg.app_root / "releases" / "0.3.0.partial").mkdir()
    assert main.verify_pending(env.cfg, env.deps()) == 0
    st = env.status()
    assert st["state"] == "failed" and st["request_id"] == "r1" and st["message"]
    assert env.release_names() == ["0.1.0", "0.2.0"]


def test_verify_pending_leaves_terminal_status_alone(env):
    _device(env)
    env.request("0.3.0", "r1")
    status.write(env.cfg.update_dir, "done", "0.3.0", "", "r1")
    before = (env.cfg.update_dir / "status.json").read_bytes()
    main.verify_pending(env.cfg, env.deps())
    assert (env.cfg.update_dir / "status.json").read_bytes() == before


def test_verify_pending_repairs_dangling_current(env):
    _device(env)
    env.layout._links.replace(env.layout.current, "releases/0.9.0")  # points at nothing
    main.verify_pending(env.cfg, env.deps())
    assert env.layout.active_version() == "0.2.0"
    assert env.restarts() == 1


def test_verify_pending_without_update_dir_still_recovers(env):
    import shutil

    _pending(env)
    shutil.rmtree(env.cfg.update_dir)
    env.app_started()
    assert main.verify_pending(env.cfg, env.deps()) == 1
    assert env.layout.active_version() == "0.2.0"
    assert not env.cfg.update_dir.exists()  # never created by root: the app owns it


# --- install-local (install.sh) ---------------------------------------------------------------

def _checkout(tmp_path, version="0.1.0", deploy_level=1):
    src = tmp_path / f"checkout-{version}-{len(list(tmp_path.iterdir()))}"
    (src / "backend" / "stockticker").mkdir(parents=True)
    (src / "backend" / "stockticker" / "__init__.py").write_text("")
    (src / "backend" / "pyproject.toml").write_text("[project]\n")
    (src / "backend" / ".venv" / "Lib").mkdir(parents=True)
    (src / "backend" / "stockticker" / "__pycache__").mkdir()
    (src / "backend" / "stockticker.egg-info").mkdir()
    (src / "frontend").mkdir()
    (src / "frontend" / "index.html").write_text("<!doctype html>")
    (src / "frontend" / "node_modules").mkdir()
    (src / "VERSION").write_text(version + "\n")
    (src / "release.json").write_text(json.dumps({"deploy_level": deploy_level}))
    (src / "requirements.lock").write_text("x==1\n")
    (src / "README.md").write_text("not copied")
    return src


def test_install_local_first_install(env, tmp_path):
    src = _checkout(tmp_path)
    assert main.install_local(env.cfg, env.deps(), src) == 0
    rel = env.cfg.app_root / "releases" / "0.1.0"
    assert env.layout.active_version() == "0.1.0"
    assert sorted(p.name for p in rel.iterdir()) == ["VERSION", "backend", "frontend", "release.json", "requirements.lock", "venv"]
    assert not (rel / "backend" / ".venv").exists()
    assert not (rel / "backend" / "stockticker" / "__pycache__").exists()
    assert not (rel / "backend" / "stockticker.egg-info").exists()
    assert not (rel / "frontend" / "node_modules").exists()
    assert (rel / "venv" / ".complete").is_file()
    assert ["python3", "-m", "venv", str(rel / "venv")] in env.calls
    assert env.status() is None  # install.sh path does not touch the app's update dir


def test_install_local_upgrade_and_same_version(env, tmp_path):
    main.install_local(env.cfg, env.deps(), _checkout(tmp_path, "0.1.0"))
    assert main.install_local(env.cfg, env.deps(), _checkout(tmp_path, "0.2.0")) == 0
    assert env.layout.active_version() == "0.2.0"
    assert env.release_names() == ["0.1.0", "0.2.0"]
    n = len(env.calls)
    assert main.install_local(env.cfg, env.deps(), _checkout(tmp_path, "0.2.0")) == 0  # already active
    assert len(env.calls) == n


def test_install_local_build_failure_keeps_current(env, tmp_path):
    main.install_local(env.cfg, env.deps(), _checkout(tmp_path, "0.1.0"))
    env.fail_cmd = "--require-hashes"
    assert main.install_local(env.cfg, env.deps(), _checkout(tmp_path, "0.2.0")) == 1
    assert env.layout.active_version() == "0.1.0"
    assert env.release_names() == ["0.1.0"]


def test_install_local_smoke_check_failure_keeps_current(env, tmp_path):
    main.install_local(env.cfg, env.deps(), _checkout(tmp_path, "0.1.0"))
    env.fail_cmd = "import stockticker.main"
    assert main.install_local(env.cfg, env.deps(), _checkout(tmp_path, "0.2.0")) == 1
    assert env.layout.active_version() == "0.1.0"
    assert env.release_names() == ["0.1.0"]


def test_install_local_deploy_level_too_high(env, tmp_path):
    assert main.install_local(env.cfg, env.deps(deploy_level=1), _checkout(tmp_path, deploy_level=2)) == 1
    assert env.layout.active_version() is None


def test_install_local_rejects_incomplete_checkout(env, tmp_path):
    src = _checkout(tmp_path)
    (src / "requirements.lock").unlink()
    assert main.install_local(env.cfg, env.deps(), src) == 1
    assert env.layout.active_version() is None


# --- CLI config -------------------------------------------------------------------------------

def test_read_env_file(tmp_path):
    f = tmp_path / "stockticker.env"
    f.write_text('# comment\nSTOCKTICKER_REPO="Trap/Repo"\nOTHER = x\n\nBROKEN\n', "utf-8")
    assert main.read_env_file(f) == {"STOCKTICKER_REPO": "Trap/Repo", "OTHER": "x"}
    assert main.read_env_file(tmp_path / "missing") == {}


def test_load_config_prefers_process_env(tmp_path):
    f = tmp_path / "stockticker.env"
    f.write_text("STOCKTICKER_REPO=file/repo\n")
    assert main.load_config(f, {}).repo == "file/repo"
    assert main.load_config(f, {"STOCKTICKER_REPO": "env/repo"}).repo == "env/repo"
    cfg = main.load_config(tmp_path / "none", {})
    assert cfg.repo == "" and str(cfg.app_root).replace("\\", "/") == "/data/app"


def test_real_deps_read_key_and_deploy_level(tmp_path):
    key = tmp_path / "release-key.pub"
    level = tmp_path / "deploy-level"
    cfg = main.Config(key_file=key, deploy_level_file=level)
    d = main.real_deps(cfg)
    assert d.pubkey_b64 == "" and d.deploy_level == 0  # missing files: verify fails, level 0 is the safe side
    key.write_text("QUJD\n")
    level.write_text("2\n")
    d = main.real_deps(cfg)
    assert d.pubkey_b64 == "QUJD" and d.deploy_level == 2
    level.write_text("garbage")
    assert main.real_deps(cfg).deploy_level == 0


def test_status_write_is_atomic_and_complete(tmp_path, monkeypatch):
    status.write(tmp_path, "downloading", "0.3.0", request_id="r")
    assert json.loads((tmp_path / "status.json").read_text("utf-8")) == {
        "state": "downloading", "version": "0.3.0", "message": "", "request_id": "r"}

    def broken_replace(a, b):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", broken_replace)
    with pytest.raises(OSError):
        status.write(tmp_path, "failed", "0.3.0", "Ogiltig version", "r")
    monkeypatch.undo()
    assert json.loads((tmp_path / "status.json").read_text("utf-8"))["state"] == "downloading"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["status.json"]  # no temp file left behind


def test_status_write_does_not_create_update_dir(tmp_path):
    with pytest.raises(OSError):
        status.write(tmp_path / "missing", "failed", None, "x", "r")
    assert not (tmp_path / "missing").exists()
