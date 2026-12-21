"""System info ("Om") and touchscreen calibration."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import shutil
import socket
import sys
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from pathlib import Path

from .config import Config
from .events import EventBus
from .poller import SourceStatus

log = logging.getLogger(__name__)

ERR_ABORTED = "Kalibreringen avbröts"
_MB = 1024 * 1024


class CalibrationBusy(Exception):
    """A calibration is already running."""


def local_ip() -> str | None:
    """First non-loopback IPv4: connecting a UDP socket picks the outgoing interface without sending."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
    except OSError:
        return None  # offline: no route
    return None if ip.startswith("127.") else ip


def about(config: Config, status: SourceStatus, symbol_errors: dict[str, str], ip_fn: Callable[[], str | None] = local_ip) -> dict:
    try:
        usage = shutil.disk_usage(config.data_dir)
        free_mb, total_mb = usage.free // _MB, usage.total // _MB
    except OSError:
        free_mb = total_mb = None
    return {
        "version": config.version,
        "ip": ip_fn(),
        "data_free_mb": free_mb,
        "data_total_mb": total_mb,
        "source": {**asdict(status), "symbol_errors": dict(symbol_errors)},
    }


BgFactory = Callable[[list[str]], Awaitable[asyncio.subprocess.Process]]


async def default_run_bg(args: list[str]) -> asyncio.subprocess.Process:
    return await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE)


class Calibrator:
    """Runs the calibration script and relays its JSON lines as SSE `calibrate` events.

    Lines: {"corner": 0..3} (which corner to touch), {"done": true}, {"error": "..."}.
    """

    def __init__(self, script: Path, run_bg: BgFactory, bus: EventBus) -> None:
        self._script = script
        self._run_bg = run_bg
        self._bus = bus
        self._proc: asyncio.subprocess.Process | None = None
        self._task: asyncio.Task | None = None
        self._starting = False  # slot reserved while the process is being spawned

    @property
    def running(self) -> bool:
        return self._starting or (self._task is not None and not self._task.done())

    async def start(self) -> None:
        if self.running:
            raise CalibrationBusy()
        self._starting = True  # before the first await: a second caller must see the slot taken
        try:
            self._proc = await self._run_bg([sys.executable, str(self._script), "--progress"])
            self._task = asyncio.create_task(self._pump(self._proc), name="calibrate")
        finally:
            self._starting = False

    async def _pump(self, proc: asyncio.subprocess.Process) -> None:
        finished = False  # a done/error line was seen: nothing more to report on exit
        try:
            assert proc.stdout is not None
            async for raw in proc.stdout:
                try:
                    msg = json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                self._bus.publish({"type": "calibrate", **msg})
                if msg.get("done") or "error" in msg:
                    finished = True
            await proc.wait()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("calibration relay failed")
        if not finished:
            self._bus.publish({"type": "calibrate", "error": ERR_ABORTED})

    async def wait(self) -> None:
        if self._task is not None:
            await asyncio.shield(self._task)

    async def cancel(self) -> None:
        proc, task = self._proc, self._task
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.terminate()
        if task is not None:
            try:
                await asyncio.wait_for(task, 5)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()  # type: ignore[union-attr]
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
