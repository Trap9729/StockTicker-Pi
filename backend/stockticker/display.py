"""Display power through sway, and waking it by touch.

TouchWaker reads the touchscreen straight from evdev: with the HDMI output powered off, the
touch cannot be relied on to reach the browser (ruling R9, to be verified on the Pi).
"""

from __future__ import annotations

import asyncio
import glob
import logging
import os
import struct
import threading
import time
from collections.abc import Callable
from typing import Protocol

from .proc import CmdResult, run_cmd

log = logging.getLogger(__name__)

# struct input_event { struct timeval time; __u16 type, code; __s32 value; } on 64-bit Linux
# ("llHHi" there). Spelled with q so the size is 24 on the Windows dev machine too.
EVENT = struct.Struct("<qqHHi")
EV_KEY = 1
BTN_TOUCH = 0x14A
_PRESS = 1


class Display(Protocol):
    def set_power(self, on: bool) -> bool: ...


class SwayDisplay:
    """Blocking (runs swaymsg): call it from a thread.

    Off stops the HDMI signal itself (the vc4 driver shuts down the pixel clock and the PHY), not
    just the picture. "dpms", not "power": sway 1.7 only knows "dpms", and newer versions keep it
    as an alias.
    """

    def __init__(self, output: str, run: Callable[[list[str]], CmdResult] = run_cmd) -> None:
        self.output = output
        self.run = run

    def set_power(self, on: bool) -> bool:
        r = self.run(["swaymsg", "output", self.output, "dpms", "on" if on else "off"])
        return r.returncode == 0


class FakeDisplay:
    def __init__(self) -> None:
        self.calls: list[bool] = []
        self.ok = True

    def set_power(self, on: bool) -> bool:
        self.calls.append(on)
        return self.ok


class InputDevice(Protocol):
    def read(self, n: int) -> bytes: ...  # BlockingIOError: nothing yet; OSError: device gone

    def close(self) -> None: ...


class _EvdevDevice:
    def __init__(self, fd: int) -> None:
        self.fd = fd

    def read(self, n: int) -> bytes:
        return os.read(self.fd, n)

    def close(self) -> None:
        os.close(self.fd)


def open_evdev(path: str) -> InputDevice:
    # O_NONBLOCK does not exist on Windows, where this is never called.
    return _EvdevDevice(os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)))


def list_event_devices() -> list[str]:
    return sorted(glob.glob("/dev/input/event*"))


def _has_press(data: bytes) -> bool:
    usable = data[: len(data) - len(data) % EVENT.size]
    return any(
        type_ == EV_KEY and code == BTN_TOUCH and value == _PRESS
        for _sec, _usec, type_, code, value in EVENT.iter_unpack(usable)
    )


class TouchWaker:
    """Calls `on_touch` on the event loop when any input device reports BTN_TOUCH pressed.

    A background thread polls all devices (the kernel buffers events in between) and rescans
    every `rescan_s`, so a touchscreen that is unplugged and re-enumerated is picked up again.
    """

    def __init__(
        self,
        on_touch: Callable[[], None],
        *,
        loop: asyncio.AbstractEventLoop | None = None,
        opener: Callable[[str], InputDevice] = open_evdev,
        lister: Callable[[], list[str]] = list_event_devices,
        poll_s: float = 0.1,
        rescan_s: float = 10.0,
    ) -> None:
        self.on_touch = on_touch
        self.loop = loop
        self.opener = opener
        self.lister = lister
        self.poll_s = poll_s
        self.rescan_s = rescan_s
        self._devices: dict[str, InputDevice] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.loop is None:
            self.loop = asyncio.get_running_loop()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="touch-waker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)

    def scan(self) -> None:
        """Open devices that appeared, close those that left."""
        present = self.lister()
        for path in [p for p in self._devices if p not in present]:
            self._drop(path)
        for path in present:
            if path in self._devices:
                continue
            try:
                self._devices[path] = self.opener(path)
            except OSError as e:  # no permission yet, or gone again: next rescan retries
                log.debug("cannot open %s: %s", path, e)

    def poll(self) -> None:
        """Drain every device; report at most one touch."""
        touched = False
        for path, device in list(self._devices.items()):
            try:
                while data := device.read(EVENT.size * 64):
                    touched = _has_press(data) or touched
            except BlockingIOError:
                pass
            except OSError:
                self._drop(path)
        if touched:
            assert self.loop is not None
            self.loop.call_soon_threadsafe(self.on_touch)

    def _drop(self, path: str) -> None:
        device = self._devices.pop(path)
        try:
            device.close()
        except OSError:
            pass

    def _run(self) -> None:
        next_scan = 0.0
        try:
            while not self._stop.is_set():
                try:
                    if time.monotonic() >= next_scan:
                        next_scan = time.monotonic() + self.rescan_s
                        self.scan()
                    self.poll()
                except Exception:
                    log.exception("touch waker failed; retrying")
                    self._stop.wait(self.rescan_s)
                self._stop.wait(self.poll_s)
        finally:
            for path in list(self._devices):
                self._drop(path)
