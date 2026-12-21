"""Install, verify and roll back StockTicker releases. Runs as root from the read-only root fs.

Safety rules this module is built around (the owner's previous device was bricked):
- `current` only ever points at a fully built release (venv/.complete), switched atomically.
- Nothing about the running version is touched before the new one is verified and built.
- pending.json is durable BEFORE the switch, so a power cut at any later point is resolved at
  boot by verify_pending(): keep the new version if it reports healthy, else switch back.
- Every exit path for a request ends with a terminal status.json carrying its request_id.

Interface with the unprivileged app (see backend/stockticker/updates.py):
- /data/update/request.json {"version", "request_id", "requested_at"}: written by the app,
  NEVER deleted here. A request is new when status.json is missing or has another request_id.
- /data/update/status.json {"state", "version", "message", "request_id"}: written here only.
- /run/stockticker/healthy: the new app writes its version there once its UI has loaded.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import release, sign, status
from .fsutil import read_small_file
from .layout import AppLayout, LinkOps, exclusive_lock
from .versions import is_newer, parse_version

log = logging.getLogger("stockticker_updater")

ENV_FILE = Path("/etc/stockticker.env")
KEY_FILE = Path("/etc/stockticker/release-key.pub")
DEPLOY_LEVEL_FILE = Path("/etc/stockticker/deploy-level")
UPDATE_DIR = Path("/data/update")
RUN_DIR = Path("/run/stockticker")
APP_ROOT = Path("/data/app")
APP_UNIT = "stockticker.service"
HEALTH_TIMEOUT_S = 60.0
BOOT_HEALTH_TIMEOUT_S = 90.0
KEEP_RELEASES = 2
MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024
RUN_TIMEOUT_S = 30 * 60  # pip on a Pi 4 can take minutes

MSG_SIGNATURE = "Signaturen stämmer inte"
MSG_DOWNLOAD = "Kunde inte ladda ner uppdateringen"
MSG_DEPLOY_LEVEL = "Kräver systemuppdatering via SSH"
MSG_BAD_VERSION = "Ogiltig version"
MSG_NOT_NEWER = "Versionen är inte nyare än den installerade"
MSG_WRONG_PACKAGE_VERSION = "Fel version i paketet"
MSG_INSTALL = "Installationen misslyckades"
MSG_UNHEALTHY = "Den nya versionen startade inte. Den förra versionen körs igen."
MSG_INTERRUPTED = "Uppdateringen avbröts. Den förra versionen körs."
MSG_ROLLBACK_FAILED = "Återgången misslyckades. Försöker igen vid omstart."
MSG_ABORTED = "Uppdateringen avbröts"

_REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")

RunFn = Callable[..., tuple[int, str, str]]  # run(args: list[str], cwd: str | None = None)


class Terminated(Exception):
    """Raised from the SIGTERM handler so the normal cleanup/rollback paths still run."""


@dataclass
class Config:
    repo: str = ""
    app_root: Path = APP_ROOT
    update_dir: Path = UPDATE_DIR
    run_dir: Path = RUN_DIR
    key_file: Path = KEY_FILE
    deploy_level_file: Path = DEPLOY_LEVEL_FILE
    health_timeout: float = HEALTH_TIMEOUT_S
    boot_health_timeout: float = BOOT_HEALTH_TIMEOUT_S
    health_poll: float = 1.0
    app_unit: str = APP_UNIT

    @property
    def pip_cache(self) -> Path:
        return self.app_root / ".pip-cache"


@dataclass
class Deps:
    """Every side effect outside the file layout, injectable for tests."""

    http_get: Callable[[str], bytes]
    run: RunFn
    sleep: Callable[[float], None]
    clock: Callable[[], float]  # monotonic: deadlines must not jump when NTP sets the clock
    pubkey_b64: str
    deploy_level: int
    wall_clock: Callable[[], float] = time.time  # only for the informational "started" field
    links: LinkOps | None = field(default=None)  # None: real symlinks


class _Reporter:
    """Writes status.json for one request. Never raises: a full disk must not stop a rollback.
    With no update_dir or request_id it stays silent."""

    def __init__(self, update_dir: Path | None, request_id: str | None) -> None:
        self.update_dir = update_dir
        self.request_id = request_id

    def __call__(self, state: str, version: str | None = None, message: str = "") -> None:
        if self.update_dir is None or self.request_id is None:
            return
        try:
            status.write(self.update_dir, state, version, message, self.request_id)
        except Exception:  # noqa: BLE001
            log.exception("could not write status %s", state)


def _layout(cfg: Config, deps: Deps) -> AppLayout:
    return AppLayout(cfg.app_root, deps.links)


def _read_json(path: Path) -> dict | None:
    """request.json / status.json live in the app-owned /data/update: read them defensively."""
    raw = read_small_file(Path(path))
    if raw is None:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:  # includes UnicodeDecodeError
        return None
    return data if isinstance(data, dict) else None


def _read_request(update_dir: Path) -> tuple[object, str] | None:
    """(raw version, request_id), or None when there is no usable request. The version is
    validated later so that a bad one can still be answered with a failed status."""
    req = _read_json(update_dir / "request.json")
    if req is None:
        return None
    rid = req.get("request_id")
    if not isinstance(rid, str) or not _REQUEST_ID.fullmatch(rid):
        log.warning("request.json without a usable request_id: ignored")
        return None
    return req.get("version"), rid


# --- health -----------------------------------------------------------------------------------

def _read_health(run_dir: Path) -> str | None:
    raw = read_small_file(run_dir / "healthy")  # app-owned RuntimeDirectory: no symlinks/FIFOs
    if raw is None:
        return None
    try:
        return raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        return None


def _remove_health(run_dir: Path) -> None:
    try:
        (run_dir / "healthy").unlink(missing_ok=True)
    except OSError:
        log.warning("could not remove the old health file (its content is checked anyway)")


def _wait_healthy(cfg: Config, deps: Deps, version: str, timeout: float) -> bool:
    """Poll until the health file holds exactly `version`. Missing, empty or partially written
    files are simply not healthy yet."""
    deadline = deps.clock() + timeout
    while True:
        if _read_health(cfg.run_dir) == version:
            return True
        if deps.clock() >= deadline:
            return False
        deps.sleep(cfg.health_poll)


def _restart(cfg: Config, deps: Deps) -> int:
    rc, _out, err = deps.run(["systemctl", "restart", cfg.app_unit])
    if rc != 0:
        log.error("systemctl restart %s failed (%s): %s", cfg.app_unit, rc, err.strip())
    return rc


# --- building blocks shared by install, verify-pending and install-local -----------------------

def _discard(layout: AppLayout, version: str) -> None:
    """Remove a not-yet-active release of `version` (partial or built). Never the running one."""
    try:
        if version == layout.active_version():
            return
        partial = layout.partial_dir(version)
        if os.path.lexists(partial):
            shutil.rmtree(partial, ignore_errors=True)
        if os.path.lexists(layout.release_dir(version)):
            layout.remove_release(version)
    except Exception:  # noqa: BLE001
        log.exception("cleanup of %s failed; cleanup_partials retries later", version)


def _build(cfg: Config, deps: Deps, layout: AppLayout, version: str) -> None:
    """releases/<v>.partial → releases/<v> → venv → .complete marker.

    The rename comes first because a venv's scripts hard-code their absolute path, so it must be
    built where it will run. Until the marker exists the release counts as partial: it is never
    switched to, and cleanup_partials removes it after a power cut. On failure the caller deletes it.
    """
    layout.promote(version)
    release.build_venv(layout.release_dir(version), deps.run, cfg.pip_cache)
    layout.mark_complete(version)


def _record_outcome(layout: AppLayout, state: str, version: str, message: str) -> None:
    """Make the trial's decision durable in root-owned pending.json before reporting it.

    Order is always: outcome in pending.json → terminal status.json → clear pending.json. A power
    cut anywhere in between is finished at boot from the recorded outcome (status rewritten
    identically), never re-decided, and never inferred from the app-writable status.json.
    """
    try:
        pending = layout.read_pending()
        if pending is not None:
            pending["outcome"] = {"state": state, "version": version, "message": message}
            layout.write_pending(pending)
    except Exception:  # noqa: BLE001 - without it boot falls back to the normal health logic
        log.exception("could not record the outcome in pending.json")


def _finish(cfg: Config, layout: AppLayout, new: str, report: _Reporter) -> int:
    log.info("version %s is healthy", new)
    _record_outcome(layout, "done", new, "")
    report("done", new)
    try:
        layout.clear_pending()
    except Exception:  # noqa: BLE001 - boot sees the recorded outcome and finishes
        log.exception("could not clear pending.json")
    try:
        layout.prune(KEEP_RELEASES)
    except Exception:  # noqa: BLE001
        log.exception("prune failed")
    return 0


def _rollback(cfg: Config, deps: Deps, layout: AppLayout, new: str, previous: str,
              report: _Reporter, message: str) -> int:
    try:
        layout.switch_to(previous, require_complete=False)
        _restart(cfg, deps)
    except Exception:  # noqa: BLE001
        log.exception("rollback to %s failed; pending.json kept for verify-pending at boot", previous)
        report("failed", new, MSG_ROLLBACK_FAILED)
        return 1
    log.warning("rolled back from %s to %s", new, previous)
    _record_outcome(layout, "rolled_back", previous, message)
    report("rolled_back", previous, message)
    _cleanup_after_rollback(layout, new, previous)
    return 1


def _cleanup_after_rollback(layout: AppLayout, new: str, previous: str) -> None:
    try:
        if new != previous:
            layout.remove_release(new)  # atomic rename first, then the slow delete
        layout.clear_pending()
    except Exception:  # noqa: BLE001 - pending kept: boot sees current == previous and finishes
        log.exception("cleanup after rollback failed")


def _activate(cfg: Config, deps: Deps, layout: AppLayout, new: str, previous: str,
              report: _Reporter) -> int:
    """Switch to the built release `new`, restart, wait for health, roll back on anything else."""
    try:
        layout.write_pending(
            {"new": new, "previous": previous, "started": deps.wall_clock(), "request_id": report.request_id}
        )
    except Exception:  # noqa: BLE001 - nothing switched yet
        log.exception("could not write pending.json")
        try:
            layout.clear_pending()
        except Exception:  # noqa: BLE001
            pass
        _discard(layout, new)
        report("failed", new, MSG_INSTALL)
        return 1
    report("switching", new)
    try:
        _remove_health(cfg.run_dir)  # only a health report written after the switch counts
        layout.switch_to(new)
        if _restart(cfg, deps) != 0:
            return _rollback(cfg, deps, layout, new, previous, report, MSG_UNHEALTHY)
        report("waiting_health", new)
        if not _wait_healthy(cfg, deps, new, cfg.health_timeout):
            log.error("version %s did not report healthy within %ss", new, cfg.health_timeout)
            return _rollback(cfg, deps, layout, new, previous, report, MSG_UNHEALTHY)
    except Exception:  # noqa: BLE001 - includes Terminated (SIGTERM)
        log.exception("activation of %s failed", new)
        return _rollback(cfg, deps, layout, new, previous, report, MSG_UNHEALTHY)
    return _finish(cfg, layout, new, report)


def _settle_pending(cfg: Config, deps: Deps, layout: AppLayout, timeout: float, *, report_status: bool) -> int:
    """Resolve a trial left by a power cut (or a killed updater). 0 = nothing to do or new kept."""
    try:
        pending = layout.read_pending()
    except (ValueError, OSError):
        log.exception("unreadable pending.json: clearing it, current is left as it is")
        try:
            layout.clear_pending()
        except OSError:
            log.exception("could not remove pending.json")
        return 1
    if pending is None:
        return 0
    new, previous, rid = pending.get("new"), pending.get("previous"), pending.get("request_id")
    usable_rid = rid if isinstance(rid, str) and _REQUEST_ID.fullmatch(rid) else None
    report = _Reporter(cfg.update_dir if report_status else None, usable_rid)
    if parse_version(new) is None or parse_version(previous) is None:
        log.error("pending.json has bad versions %r/%r: clearing it", new, previous)
        layout.clear_pending()
        return 1
    active = layout.active_version()
    outcome = pending.get("outcome")
    if isinstance(outcome, dict):
        # The decision was made and recorded before the power cut: finish it, do not redo it.
        state, version = outcome.get("state"), outcome.get("version")
        if state == "done" and version == new and active == new:
            return _finish(cfg, layout, new, report)
        if state == "rolled_back" and version == previous and active == previous:
            report("rolled_back", previous, str(outcome.get("message") or MSG_UNHEALTHY))
            _cleanup_after_rollback(layout, new, previous)
            return 1
        log.error("recorded outcome %r does not match current %r: deciding again", outcome, active)
    if active == new:
        # Power cut (or kill) after the switch: the new version gets its health deadline now.
        if _wait_healthy(cfg, deps, new, timeout):
            return _finish(cfg, layout, new, report)
        log.error("version %s not healthy within %ss after boot", new, timeout)
        return _rollback(cfg, deps, layout, new, previous, report, MSG_UNHEALTHY)
    if active == previous:
        # Power cut before the switch, or after switching back during a rollback.
        _record_outcome(layout, "rolled_back", previous, MSG_INTERRUPTED)
        report("rolled_back", previous, MSG_INTERRUPTED)
        _cleanup_after_rollback(layout, new, previous)
        return 1
    log.error("current is %r, neither the new %r nor the previous %r: keeping current", active, new, previous)
    report("failed", new, MSG_INSTALL)  # same answer if a power cut makes boot repeat this
    try:
        if new != active:
            layout.remove_release(new)
        layout.clear_pending()
    except Exception:  # noqa: BLE001
        log.exception("cleanup of interrupted update failed")
    return 1


def _finalize_stale_status(cfg: Config) -> None:
    """A power cut during downloading/verifying/installing leaves no pending.json but a
    non-terminal status.json, which the app would show as "busy" forever. End it."""
    st = _read_json(cfg.update_dir / "status.json")
    if st is None or st.get("state") in status.TERMINAL:
        return
    rid = st.get("request_id")
    if not isinstance(rid, str) or not _REQUEST_ID.fullmatch(rid):
        return
    version = st.get("version") if parse_version(st.get("version")) else None
    _Reporter(cfg.update_dir, rid)("failed", version, MSG_ABORTED)


def _ensure_current_valid(cfg: Config, deps: Deps, layout: AppLayout) -> None:
    """Last line of defence at boot: if `current` points at a directory that does not exist,
    point it at the newest complete release instead of leaving a black screen."""
    active = layout.active_version()
    if active is not None and layout.release_dir(active).is_dir():
        return
    complete = sorted((v for v in layout.versions() if layout.is_complete(v)), key=parse_version, reverse=True)
    if not complete:
        log.error("current is %r and there is no complete release to fall back to", active)
        return
    log.error("current is %r (missing): switching to %s", active, complete[0])
    layout.switch_to(complete[0])
    _restart(cfg, deps)


# --- install (from the app's request) ---------------------------------------------------------

def install(cfg: Config, deps: Deps) -> int:
    layout = _layout(cfg, deps)
    with exclusive_lock(layout.lock_file) as locked:
        if not locked:
            log.warning("another updater run holds the lock: exiting without changes")
            return 0
        return _install_locked(cfg, deps, layout)


def _install_locked(cfg: Config, deps: Deps, layout: AppLayout) -> int:
    req = _read_request(cfg.update_dir)
    if req is None:
        log.info("no usable update request")
        return 0
    version, rid = req
    st = _read_json(cfg.update_dir / "status.json")
    if st is not None and st.get("request_id") == rid:
        log.info("request %s already handled (%s)", rid, st.get("state"))
        return 0
    report = _Reporter(cfg.update_dir, rid)
    if parse_version(version) is None:
        log.error("invalid version in request: %r", version)
        report("failed", None, MSG_BAD_VERSION)
        return 1
    assert isinstance(version, str)
    report("downloading", version)  # first answer, before anything slow
    try:
        return _install_remote(cfg, deps, layout, version, report)
    except Exception:  # noqa: BLE001 - _activate handles its own failures, so this is pre-switch
        log.exception("install of %s failed", version)
        _discard(layout, version)
        report("failed", version, MSG_INSTALL)
        return 1


def _install_remote(cfg: Config, deps: Deps, layout: AppLayout, version: str, report: _Reporter) -> int:
    if os.path.lexists(layout.pending_file):
        # Boot verification did not run: settle that trial first so `previous` is right.
        _settle_pending(cfg, deps, layout, cfg.boot_health_timeout, report_status=False)
    layout.cleanup_partials()
    layout.remove_unverified_newer()
    active = layout.active_version()
    if active is None:
        log.error("no active version: use install-local")
        report("failed", version, MSG_INSTALL)
        return 1
    if not is_newer(version, active):
        log.error("refusing %s: not newer than the active %s", version, active)
        report("failed", version, MSG_NOT_NEWER)
        return 1
    try:
        tar, sig = release.fetch(cfg.repo, version, deps.http_get)
    except Exception:  # noqa: BLE001
        log.exception("download of %s failed", version)
        report("failed", version, MSG_DOWNLOAD)
        return 1

    report("verifying", version)
    if not sign.verify(deps.pubkey_b64, tar, sig):
        log.error("bad signature for %s", version)
        report("failed", version, MSG_SIGNATURE)
        return 1
    try:
        manifest = release.peek_manifest(tar)
    except release.PackageError:
        log.exception("bad package %s", version)
        report("failed", version, MSG_INSTALL)
        return 1
    if manifest["version"] != version:
        log.error("package says %s, requested %s", manifest["version"], version)
        report("failed", version, MSG_WRONG_PACKAGE_VERSION)
        return 1
    if manifest["deploy_level"] > deps.deploy_level:
        log.error("%s needs deploy level %s, device has %s", version, manifest["deploy_level"], deps.deploy_level)
        report("failed", version, MSG_DEPLOY_LEVEL)
        return 1

    report("installing", version)
    try:
        if os.path.lexists(layout.release_dir(version)):
            layout.remove_release(version)  # left by an interrupted attempt; never active (newer)
        layout.releases.mkdir(parents=True, exist_ok=True)
        release.unpack(tar, layout.partial_dir(version))
        if release.read_manifest(layout.partial_dir(version))["version"] != version:
            raise release.PackageError("VERSION changed between checks")
        _build(cfg, deps, layout, version)
    except Exception:  # noqa: BLE001
        log.exception("installing %s failed", version)
        _discard(layout, version)
        report("failed", version, MSG_INSTALL)
        return 1
    return _activate(cfg, deps, layout, version, active, report)


# --- verify-pending (boot) --------------------------------------------------------------------

def verify_pending(cfg: Config, deps: Deps) -> int:
    layout = _layout(cfg, deps)
    with exclusive_lock(layout.lock_file) as locked:
        if not locked:
            log.warning("another updater run holds the lock: exiting without changes")
            return 0
        rc = 1
        try:
            rc = _settle_pending(cfg, deps, layout, cfg.boot_health_timeout, report_status=True)
        except Exception:  # noqa: BLE001
            log.exception("verify-pending failed")
        for step in (lambda: _finalize_stale_status(cfg),
                     lambda: _ensure_current_valid(cfg, deps, layout),
                     layout.remove_unverified_newer,  # after the repair: never removes the fallback
                     layout.cleanup_partials):
            try:
                step()
            except Exception:  # noqa: BLE001
                log.exception("boot check failed")
        return rc


# --- install-local (install.sh) ---------------------------------------------------------------

_COPY_IGNORE = shutil.ignore_patterns(".venv", "venv", "__pycache__", "*.pyc", "*.egg-info", "node_modules",
                                      ".pytest_cache", "build", "dist")


def install_local(cfg: Config, deps: Deps, source: Path) -> int:
    """Install a trusted local checkout (no signature) and switch to it. No restart: install.sh
    enables and starts the units itself."""
    layout = _layout(cfg, deps)
    with exclusive_lock(layout.lock_file) as locked:
        if not locked:
            log.error("another updater run holds the lock")
            return 1
        try:
            return _install_local_locked(cfg, deps, layout, Path(source))
        except Exception:  # noqa: BLE001
            log.exception("install-local failed")
            return 1


def _install_local_locked(cfg: Config, deps: Deps, layout: AppLayout, source: Path) -> int:
    missing = sorted(n for n in release.EXPECTED_TOP if not (source / n).exists())
    if missing:
        log.error("%s is missing %s", source, missing)
        return 1
    manifest = release.read_manifest(source)
    version = manifest["version"]
    if manifest["deploy_level"] > deps.deploy_level:
        log.error("%s needs deploy level %s, device has %s", version, manifest["deploy_level"], deps.deploy_level)
        return 1
    if layout.active_version() == version and layout.is_complete(version):
        log.info("%s is already installed and active (bump VERSION to reinstall)", version)
        return 0
    layout.releases.mkdir(parents=True, exist_ok=True)
    layout.cleanup_partials()
    try:
        if os.path.lexists(layout.release_dir(version)):
            layout.remove_release(version)
        partial = layout.partial_dir(version)
        partial.mkdir()
        for name in sorted(release.TOP_FILES):
            shutil.copyfile(source / name, partial / name)
        for name in ("backend", "frontend"):
            shutil.copytree(source / name, partial / name, ignore=_COPY_IGNORE)
        if release.read_manifest(partial)["version"] != version:
            raise release.PackageError("VERSION changed while copying")
        _build(cfg, deps, layout, version)
    except Exception:
        _discard(layout, version)
        raise
    layout.switch_to(version)
    try:
        layout.prune(KEEP_RELEASES)
    except Exception:  # noqa: BLE001
        log.exception("prune failed")
    log.info("installed %s from %s", version, source)
    return 0


# --- CLI --------------------------------------------------------------------------------------

def read_env_file(path: Path) -> dict[str, str]:
    """KEY=VALUE lines (systemd EnvironmentFile style, optional quotes, # comments)."""
    try:
        text = Path(path).read_text("utf-8")
    except (OSError, UnicodeDecodeError):
        return {}
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (s.strip() for s in line.split("=", 1))
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[key] = value
    return out


def load_config(env_file: Path = ENV_FILE, environ=os.environ) -> Config:
    repo = environ.get("STOCKTICKER_REPO") or read_env_file(env_file).get("STOCKTICKER_REPO", "")
    return Config(repo=repo)


def _http_get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "stockticker-updater"})
    with urllib.request.urlopen(req, timeout=60) as r:  # follows GitHub's redirect to its CDN
        data = r.read(MAX_DOWNLOAD_BYTES + 1)
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise OSError(f"{url} is larger than {MAX_DOWNLOAD_BYTES} bytes")
    return data


def _run(args: list[str], cwd: str | None = None) -> tuple[int, str, str]:
    try:
        p = subprocess.run(args, cwd=cwd, capture_output=True, text=True, errors="replace", timeout=RUN_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except FileNotFoundError as e:
        return 127, "", str(e)
    return p.returncode, p.stdout, p.stderr


def real_deps(cfg: Config) -> Deps:
    try:
        pub = cfg.key_file.read_text("ascii").strip()
    except (OSError, UnicodeDecodeError):
        pub = ""  # no key: every signature check fails, nothing gets installed
    try:
        level = int(cfg.deploy_level_file.read_text("ascii").strip())
    except (OSError, ValueError, UnicodeDecodeError):
        level = 0  # unknown: the safe side, releases needing a level >= 1 are refused
    return Deps(http_get=_http_get, run=_run, sleep=time.sleep, clock=time.monotonic,
                pubkey_b64=pub, deploy_level=max(level, 0))


def _on_signal(signum, _frame) -> None:
    raise Terminated(f"signal {signum}")


def cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m stockticker_updater")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("install", help="install the version in /data/update/request.json")
    sub.add_parser("verify-pending", help="boot: settle an update interrupted by a power cut")
    local = sub.add_parser("install-local", help="install a local checkout (install.sh)")
    local.add_argument("--source", required=True, type=Path)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stderr)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, _on_signal)
    cfg = load_config()
    deps = real_deps(cfg)
    if args.cmd == "install":
        return install(cfg, deps)
    if args.cmd == "verify-pending":
        return verify_pending(cfg, deps)
    return install_local(cfg, deps, args.source)
