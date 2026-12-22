"""Night mode: when it is night, and what that does to the screen.

State "day" | "dim" (the page draws a dark overlay) | "off" (the HDMI output is powered off).
A touch calls wake(), which holds "day" for WAKE_SECONDS. Unsynced clock: always "day".
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from .alerts import AlertEngine
from .display import Display
from .events import EventBus
from .settings import Night, Settings

log = logging.getLogger(__name__)

WAKE_SECONDS = 300
EVALUATE_SECONDS = 30

NightState = Literal["day", "dim", "off"]
_WEEKEND_EVENINGS = (4, 5)  # Friday, Saturday


def in_night(night: Night, local: datetime) -> bool:
    """`local` is wall-clock time in the user's timezone, without tzinfo.

    Each *evening date* has one window, and that evening's weekday decides which setting it
    uses. It starts that day (a start from 12:00) or the next one, and ends at the first `end`
    after its start, so it may still be running two dates later.
    """
    return any(_in_window_of(night, local.date() - timedelta(days=n), local) for n in range(3))


def _in_window_of(night: Night, evening: date, local: datetime) -> bool:
    window = night.weekend if evening.weekday() in _WEEKEND_EVENINGS else night.weekday
    start_t = datetime.strptime(window.start, "%H:%M")
    end_t = datetime.strptime(window.end, "%H:%M")
    duration = (end_t - start_t) % timedelta(days=1)  # zero when start == end: never night
    day = evening if start_t.hour >= 12 else evening + timedelta(days=1)
    start = datetime.combine(day, start_t.time())
    return start <= local < start + duration


class NightController:
    def __init__(
        self,
        get_settings: Callable[[], Settings],
        display: Display,
        alerts: AlertEngine,
        synced: Callable[[], Awaitable[bool]],
        bus: EventBus,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.get_settings = get_settings
        self.display = display
        self.alerts = alerts
        self.synced = synced
        self.bus = bus
        self.clock = clock
        self.state: NightState = "day"
        self._wake_until = 0.0
        self._synced_last: bool | None = None
        self._powered: bool | None = None  # unknown at startup: the first evaluate sets it
        self._power_failed = False
        self._power_lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()

    async def run(self) -> None:
        """Evaluate every EVALUATE_SECONDS, and at once when the settings are saved."""
        events = self.bus.subscribe()  # before the first round: a save during it is not missed
        try:
            while True:
                try:
                    await self.evaluate()
                except Exception:
                    log.exception("night mode evaluation failed")
                await self._next_round(events)
        finally:
            self.bus.unsubscribe(events)

    async def _next_round(self, events: asyncio.Queue[dict]) -> None:
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(EVALUATE_SECONDS):
                while (await events.get())["type"] != "settings":
                    pass

    async def evaluate(self) -> None:
        synced = await self.synced()
        if synced != self._synced_last:
            self._synced_last = synced
            self.bus.publish({"type": "clock", "synced": synced})  # the status bar's "Tiden ej synkad"
        self._set_state(self._wanted(synced))
        await self._apply_power()

    def wake(self) -> None:
        """A touch. Call on the event-loop thread; never blocks."""
        self._wake_until = self.clock() + WAKE_SECONDS
        self._set_state("day")
        # Always: an "off" may still be in flight, and then _powered does not show it yet.
        task = asyncio.create_task(self._apply_power())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def close(self) -> None:
        """Shutdown, after run() is cancelled: leave the display on. Nothing would be left to
        wake it, and the next start may fail."""
        await asyncio.gather(*self._tasks, return_exceptions=True)
        async with self._power_lock:
            if self._powered is not True:
                try:
                    await self._switch(True)
                except Exception:  # the rest of the shutdown must still happen
                    log.exception("could not turn the display on at shutdown")

    def _wanted(self, synced: bool) -> NightState:
        settings = self.get_settings()
        if not synced or not settings.night.enabled:
            return "day"
        now = self.clock()
        # The upper bound ignores a wake left over from before the clock was stepped back.
        if now < self._wake_until <= now + WAKE_SECONDS:
            return "day"
        local = datetime.fromtimestamp(now, ZoneInfo(settings.timezone)).replace(tzinfo=None)
        return settings.night.action if in_night(settings.night, local) else "day"

    def _set_state(self, state: NightState) -> None:
        if state == self.state:
            return
        self.state = state
        self.bus.publish({"type": "night", "state": state})
        if state == "day":
            self.alerts.release_night_queue()

    async def _apply_power(self) -> None:
        # The lock keeps a slow "off" from landing after a later "on"; the state is read inside it.
        async with self._power_lock:
            want = self.state != "off"
            if want != self._powered:
                await self._switch(want)

    async def _switch(self, on: bool) -> None:
        """Run one power command; the caller holds the lock.

        A thread cannot be cancelled, so cancellation waits for the command: releasing the lock
        earlier would let this command land after a later one.
        """
        command = asyncio.ensure_future(asyncio.to_thread(self.display.set_power, on))
        cancelled: asyncio.CancelledError | None = None
        while not command.done():
            try:
                await asyncio.wait([command])  # does not cancel `command` when we are cancelled
            except asyncio.CancelledError as e:
                cancelled = e
        ok = command.exception() is None and command.result()
        # A failed or timed-out command may still have acted: unknown, so the next one is sent.
        self._powered = on if ok else None
        if ok:
            self._power_failed = False
        elif not self._power_failed:  # retried every evaluate: log once
            self._power_failed = True
            log.warning("could not turn the display %s", "on" if on else "off")
        if cancelled is not None:
            raise cancelled
        command.result()  # re-raise what set_power raised
