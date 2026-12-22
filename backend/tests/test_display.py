from __future__ import annotations

import asyncio
import os
import struct
import sys
import threading

import pytest

from stockticker.display import EVENT, FakeDisplay, SwayDisplay, TouchWaker, open_evdev
from stockticker.proc import CmdResult

EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
BTN_TOUCH = 0x14A


def event(type_: int, code: int, value: int) -> bytes:
    return struct.pack("<qqHHi", 1, 2, type_, code, value)


TAP = event(EV_KEY, BTN_TOUCH, 1) + event(EV_SYN, 0, 0)


def test_sway_display_runs_swaymsg():
    calls = []
    display = SwayDisplay("HDMI-A-1", run=lambda args: (calls.append(args), CmdResult(0, "", ""))[1])
    assert display.set_power(False) is True
    assert display.set_power(True) is True
    assert calls == [
        ["swaymsg", "output", "HDMI-A-1", "power", "off"],
        ["swaymsg", "output", "HDMI-A-1", "power", "on"],
    ]


def test_sway_display_reports_failure():
    display = SwayDisplay("HDMI-A-1", run=lambda args: CmdResult(127, "", "not found: swaymsg"))
    assert display.set_power(False) is False


def test_fake_display_records_calls():
    display = FakeDisplay()
    display.set_power(False)
    display.set_power(True)
    assert display.calls == [False, True]


def test_input_event_is_the_64_bit_layout():
    assert EVENT.size == 24


class FakeDevice:
    def __init__(self):
        self.chunks: list[bytes] = []
        self.gone = False
        self.closed = False

    def read(self, n: int) -> bytes:
        if self.gone:
            raise OSError(19, "No such device")
        if not self.chunks:
            raise BlockingIOError()
        return self.chunks.pop(0)

    def close(self) -> None:
        self.closed = True


class Bus:
    """A /dev/input that tests can plug devices into."""

    def __init__(self):
        self.present: dict[str, FakeDevice] = {}
        self.opened: list[str] = []

    def lister(self) -> list[str]:
        return list(self.present)

    def opener(self, path: str) -> FakeDevice:
        self.opened.append(path)
        return self.present[path]


class Loop:
    def __init__(self):
        self.calls = 0

    def call_soon_threadsafe(self, fn):
        self.calls += 1
        fn()


def make(bus: Bus):
    touches: list[int] = []
    waker = TouchWaker(lambda: touches.append(1), loop=Loop(), opener=bus.opener, lister=bus.lister)
    return waker, touches


def test_touch_press_wakes_once_per_batch():
    bus = Bus()
    dev = bus.present["/dev/input/event0"] = FakeDevice()
    waker, touches = make(bus)
    waker.scan()
    dev.chunks = [TAP + TAP, TAP]
    waker.poll()
    assert touches == [1]
    waker.poll()
    assert touches == [1]  # nothing new


@pytest.mark.parametrize(
    "data",
    [
        event(EV_KEY, BTN_TOUCH, 0),  # release
        event(EV_KEY, 30, 1),  # a keyboard key
        event(EV_ABS, BTN_TOUCH, 1),
        TAP[:10],  # truncated
    ],
)
def test_other_events_do_not_wake(data):
    bus = Bus()
    dev = bus.present["/dev/input/event0"] = FakeDevice()
    waker, touches = make(bus)
    waker.scan()
    dev.chunks = [data]
    waker.poll()
    assert touches == []


def test_devices_can_vanish_and_appear():
    bus = Bus()
    first = bus.present["/dev/input/event0"] = FakeDevice()
    waker, touches = make(bus)
    waker.scan()
    first.gone = True
    waker.poll()  # no exception
    assert first.closed
    del bus.present["/dev/input/event0"]
    second = bus.present["/dev/input/event1"] = FakeDevice()
    waker.scan()
    second.chunks = [TAP]
    waker.poll()
    assert touches == [1]
    waker.scan()
    assert bus.opened == ["/dev/input/event0", "/dev/input/event1"]  # an open device is not reopened


def test_a_device_that_leaves_the_listing_is_closed():
    bus = Bus()
    dev = bus.present["/dev/input/event0"] = FakeDevice()
    waker, _ = make(bus)
    waker.scan()
    bus.present.clear()
    waker.scan()
    assert dev.closed


def test_unopenable_device_is_retried():
    bus = Bus()
    bus.present["/dev/input/event0"] = FakeDevice()
    fail = [True]

    def opener(path):
        if fail.pop() if fail else False:
            raise PermissionError(13, "denied")
        return bus.opener(path)

    waker = TouchWaker(lambda: None, loop=Loop(), opener=opener, lister=bus.lister)
    waker.scan()
    waker.scan()
    assert bus.opened == ["/dev/input/event0"]


async def test_thread_wakes_on_the_event_loop_and_stops():
    bus = Bus()
    dev = bus.present["/dev/input/event0"] = FakeDevice()
    dev.chunks = [TAP]
    woke = asyncio.Event()
    threads = []

    def on_touch():
        threads.append(threading.current_thread())
        woke.set()

    waker = TouchWaker(on_touch, opener=bus.opener, lister=bus.lister, poll_s=0.01)
    waker.start()
    try:
        async with asyncio.timeout(5):
            await woke.wait()
    finally:
        waker.stop()
    assert threads == [threading.current_thread()]
    assert not waker.running and dev.closed


@pytest.mark.skipif(sys.platform == "win32", reason="needs POSIX mkfifo and O_NONBLOCK")
def test_open_evdev_reads_without_blocking(tmp_path):
    path = str(tmp_path / "event0")
    os.mkfifo(path)
    dev = open_evdev(path)
    writer = os.open(path, os.O_WRONLY)
    try:
        with pytest.raises(BlockingIOError):
            dev.read(EVENT.size)
        os.write(writer, TAP)
        assert dev.read(EVENT.size * 64) == TAP
    finally:
        os.close(writer)
        dev.close()
