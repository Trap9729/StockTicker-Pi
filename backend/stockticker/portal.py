"""The captive-portal window: a separate Chromium on top of the app, with an on-screen keyboard.

The hotel's login page is untrusted and must not take over the kiosk page, so it gets its own
window and its own profile. How sway places the window is decided in the deploy files, matched
on the --class value. Blocking: async callers use `asyncio.to_thread`.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from typing import Protocol
from urllib.parse import urlsplit

from .config import PORTAL_ARGS, PORTAL_KEYBOARD_CMD

log = logging.getLogger(__name__)

# A plain http page: a captive portal can only redirect what is not encrypted.
DEFAULT_URL = "http://neverssl.com"
BROWSERS = ("chromium-browser", "chromium")
STOP_SECONDS = 3.0


class PortalError(Exception):
    """The portal window could not be opened."""


class Process(Protocol):
    def poll(self) -> int | None: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...

    def wait(self, timeout: float | None = None) -> int: ...


def spawn(args: list[str]) -> subprocess.Popen:
    # DEVNULL: nobody reads the output, and a full pipe would freeze the browser.
    return subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class FakeProcess:
    """For fake hardware: "runs" until it is told to stop."""

    def __init__(self, args: list[str]) -> None:
        self.args = args
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.returncode = 0

    def kill(self) -> None:
        self.returncode = -9

    def wait(self, timeout: float | None = None) -> int:
        return self.returncode or 0


class PortalWindow:
    def __init__(
        self,
        run_bg: Callable[[list[str]], Process] = spawn,
        *,
        browser: str = "",  # empty = the first of BROWSERS on PATH
        args: Sequence[str] = PORTAL_ARGS,
        keyboard: bool = True,
        keyboard_cmd: Sequence[str] = PORTAL_KEYBOARD_CMD,
        which: Callable[[str], str | None] = shutil.which,
    ) -> None:
        self._run_bg = run_bg
        self._browser = browser
        self._args = list(args)
        self._keyboard_cmd = list(keyboard_cmd) if keyboard else []
        self._which = which
        self._lock = threading.Lock()  # open and close run in worker threads
        self._window: Process | None = None
        self._keyboard: Process | None = None

    @property
    def is_open(self) -> bool:
        return self._window is not None and self._window.poll() is None

    def open(self, url: str = DEFAULT_URL) -> None:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError("the portal URL must be http or https")
        with self._lock:
            self._close()
            browser = self._browser or next((path for name in BROWSERS if (path := self._which(name))), None)
            if browser is None:
                raise PortalError("no Chromium on PATH")
            try:
                self._window = self._run_bg([browser, f"--app={url}", *self._args])
            except OSError as e:
                raise PortalError("could not start the browser") from e
            if self._keyboard_cmd:
                try:
                    self._keyboard = self._run_bg(list(self._keyboard_cmd))
                except OSError:  # the window is still useful with a USB keyboard or a button
                    log.warning("could not start the on-screen keyboard", exc_info=True)

    def close(self) -> None:
        with self._lock:
            self._close()

    def _close(self) -> None:
        procs = [p for p in (self._window, self._keyboard) if p is not None]
        self._window = self._keyboard = None
        for p in procs:  # all at once, so that they share the STOP_SECONDS
            _signal(p.terminate)
        deadline = time.monotonic() + STOP_SECONDS
        for p in procs:
            try:
                p.wait(timeout=max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                _signal(p.kill)
                p.wait()


def _signal(send: Callable[[], None]) -> None:
    try:
        send()
    except ProcessLookupError:
        pass  # already gone; wait() still reaps it
