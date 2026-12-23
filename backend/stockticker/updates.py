"""Update check against the VERSION file on GitHub's main branch, install request, status relay.

The install itself is done by a separate root-owned updater service. This module only
(1) asks GitHub which version main holds, (2) drops request.json and starts that service, and
(3) relays the updater's status.json to the UI. It also reports UI health to the updater.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable

import httpx

from .atomic import atomic_write_bytes, atomic_write_json
from .config import Config
from .events import EventBus
from .proc import CmdResult, run_cmd

log = logging.getLogger(__name__)

ERR_NO_GITHUB = "Ingen kontakt med GitHub"
ERR_NO_REPO = "Inget repo inställt"
ERR_START = "Kunde inte starta uppdateringen"
ERR_NOT_STARTED = "Uppdateringen startade inte"
START_TIMEOUT_S = 60.0
TERMINAL_STATES = frozenset({"idle", "done", "failed", "rolled_back"})
POLL_INTERVAL_S = 2.0
UNIT = "stockticker-updater.service"

BRANCH = "main"

_SEMVER = re.compile(r"(\d+)\.(\d+)\.(\d+)", re.ASCII)


class InstallError(Exception):
    """The updater could not be started."""


def parse_version(version: str) -> tuple[int, int, int] | None:
    m = _SEMVER.fullmatch(version or "")
    return (int(m[1]), int(m[2]), int(m[3])) if m else None


async def latest_version(client: httpx.AsyncClient, repo: str) -> str | None:
    """VERSION on the main branch; None when the file is missing or is not X.Y.Z.

    Through the API: raw.githubusercontent.com may serve a copy that is some minutes old.
    Network errors and non-404 error statuses raise httpx.HTTPError for the caller to report.
    """
    r = await client.get(
        f"https://api.github.com/repos/{repo}/contents/VERSION",
        params={"ref": BRANCH},
        headers={"Accept": "application/vnd.github.raw+json"},
    )
    if r.status_code == 404:
        return None
    r.raise_for_status()
    version = r.text.strip()
    return version if parse_version(version) else None


class UpdateManager:
    def __init__(
        self,
        config: Config,
        client: httpx.AsyncClient,
        run: Callable[[list[str]], CmdResult] = run_cmd,
        bus: EventBus | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._clock = clock
        self._config = config
        self._client = client
        self._run = run
        self._bus = bus or EventBus()
        self._sleep = sleep
        self._poll_task: asyncio.Task | None = None

    async def check(self) -> dict:
        cfg = self._config
        if not cfg.repo:
            return {"available": False, "error": ERR_NO_REPO}
        try:
            latest = await latest_version(self._client, cfg.repo)
        except httpx.HTTPError:
            return {"available": False, "error": ERR_NO_GITHUB}
        current = parse_version(cfg.version)
        available = latest is not None and current is not None and parse_version(latest) > current
        return {"current": cfg.version, "latest": latest, "available": available}

    def request_install(self, version: str) -> None:
        """Blocking (writes files, runs systemctl): call it via asyncio.to_thread.

        The updater echoes `request_id` in every status.json it writes; this app never writes
        status.json itself, so a stale or foreign status can never be mistaken for ours.
        """
        cfg = self._config
        request = {"version": version, "request_id": uuid.uuid4().hex, "requested_at": self._clock()}
        try:
            atomic_write_json(cfg.update_dir / "request.json", request)
        except OSError as e:
            log.error("could not write the update request: %s", e)
            raise InstallError(ERR_START) from e
        if cfg.fake_hw:
            return  # no updater on a dev PC
        try:
            result = self._run(["systemctl", "start", "--no-block", UNIT])
        except OSError as e:
            log.error("starting %s failed: %s", UNIT, e)
            raise InstallError(ERR_START) from e
        if result.returncode != 0:
            log.error("starting %s failed (%s): %s", UNIT, result.returncode, result.stderr.strip())
            raise InstallError(ERR_START)

    def _read_json(self, name: str) -> dict | None:
        try:
            data = json.loads((self._config.update_dir / name).read_text("utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def status(self) -> dict:
        """Status of the latest request only: idle when none, `requested` until the updater answers.

        Contract with the updater: it NEVER deletes request.json (the next request replaces it),
        so this app can always tell which request a status.json belongs to, even after a restart.
        """
        request = self._read_json("request.json")
        if not request or not request.get("request_id"):
            return {"state": "idle"}
        status = self._read_json("status.json")
        if status and "state" in status and status.get("request_id") == request["request_id"]:
            return status
        # `systemctl start --no-block` succeeds even if the unit never gets going.
        if self._clock() - float(request.get("requested_at") or 0) > START_TIMEOUT_S:
            return {"state": "failed", "message": ERR_NOT_STARTED}
        return {"state": "requested", "version": request.get("version")}

    def is_busy(self) -> bool:
        return self.status().get("state") not in TERMINAL_STATES

    def mark_ui_healthy(self, version: str) -> bool:
        """The updater waits for this file after switching versions. Only our own version counts."""
        if version != self._config.version:
            log.info("ui reported version %r, running %r: not marking healthy", version, self._config.version)
            return False
        atomic_write_bytes(self._config.run_dir / "healthy", version.encode("utf-8"))  # creates run_dir
        return True

    def start_polling(self) -> None:
        """Relay status.json changes to the UI until the updater reaches a terminal state."""
        if self._poll_task is not None and not self._poll_task.done():
            return
        if self.status().get("state") in TERMINAL_STATES:
            return
        self._poll_task = asyncio.create_task(self._poll(), name="update-status")

    async def _poll(self) -> None:
        while True:
            status = self.status()
            self._bus.publish({"type": "update", **status})
            if status.get("state") in TERMINAL_STATES:
                return
            await self._sleep(POLL_INTERVAL_S)

    async def stop(self) -> None:
        task = self._poll_task
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
