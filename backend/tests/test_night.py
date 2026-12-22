from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import threading
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

import stockticker.app as app_module
from stockticker.alerts import AlertEngine
from stockticker.app import Deps, create_app
from stockticker.display import FakeDisplay, SwayDisplay
from stockticker.events import EventBus
from stockticker.night import WAKE_SECONDS, NightController, in_night
from stockticker.proc import CmdResult
from stockticker.quotes.fake import FakeSource
from stockticker.settings import Night, NightWindow, Settings
from stockticker.settings_store import SettingsStore
from stockticker.tools import AlertEvent

W = NightWindow
N = Night(enabled=True, weekday=W(start="23:00", end="07:00"), weekend=W(start="01:00", end="09:00"))


def at(s):
    return datetime.fromisoformat(s)


def test_weekday_crossing_midnight():
    assert in_night(N, at("2026-12-22T23:30"))
    assert in_night(N, at("2026-12-23T06:59"))
    assert not in_night(N, at("2026-12-23T07:00"))
    assert not in_night(N, at("2026-12-22T22:59"))


def test_friday_night_uses_weekend():
    # Fri 25th evening: weekend window Sat 01:00-09:00
    assert not in_night(N, at("2026-12-25T23:30"))
    assert in_night(N, at("2026-12-26T08:00"))


def test_saturday_is_weekend_and_sunday_is_weekday():
    assert in_night(N, at("2026-12-27T08:00"))  # Sat 26th evening
    assert in_night(N, at("2026-12-27T23:30"))  # Sun 27th evening: 23:00


def test_thursday_night_is_weekday():
    # Thu 24th evening: 23:00-07:00
    assert in_night(N, at("2026-12-25T06:30"))
    assert not in_night(N, at("2026-12-25T08:00"))


def test_equal_start_end_never():
    n = Night(enabled=True, weekday=W(start="22:00", end="22:00"))
    assert not in_night(n, at("2026-12-22T22:30"))
    assert not in_night(n, at("2026-12-23T08:00"))


def same(start, end):
    return Night(enabled=True, weekday=W(start=start, end=end), weekend=W(start=start, end=end))


def test_an_end_after_noon_is_not_cut_off():
    n = same("22:00", "13:00")
    assert in_night(n, at("2026-12-23T12:30"))
    assert not in_night(n, at("2026-12-23T13:00"))
    assert not in_night(n, at("2026-12-23T21:59"))


def test_an_evening_end_after_the_start_ends_the_same_evening():
    n = same("22:00", "23:00")
    assert in_night(n, at("2026-12-22T22:30"))
    assert not in_night(n, at("2026-12-22T23:00"))
    assert not in_night(n, at("2026-12-23T11:00"))


def test_end_before_a_morning_start_is_a_23_hour_night():
    n = same("07:00", "06:00")
    assert in_night(n, at("2026-12-22T10:00"))
    assert in_night(n, at("2026-12-23T05:00"))  # still the window that began Tuesday 07:00
    assert not in_night(n, at("2026-12-23T06:00"))
    assert not in_night(n, at("2026-12-23T06:59"))
    assert in_night(n, at("2026-12-23T07:00"))


def test_weekend_to_weekday_boundary():
    assert not in_night(N, at("2026-12-27T00:00"))  # Sat 26th evening: weekend, from 01:00
    assert in_night(N, at("2026-12-27T08:00"))
    assert not in_night(N, at("2026-12-27T22:59"))
    assert in_night(N, at("2026-12-27T23:00"))  # Sun 27th evening: weekday
    assert not in_night(N, at("2026-12-28T08:00"))


# ---- controller ---------------------------------------------------------------------

TZ = ZoneInfo("Europe/Stockholm")


def epoch(s: str) -> float:
    return datetime.fromisoformat(s).replace(tzinfo=TZ).timestamp()


class Rig:
    def __init__(self, tmp_path, *, now="2026-12-22T23:30", synced=True, action="off", enabled=True):
        self.settings = Settings(night=N.model_copy(update={"action": action, "enabled": enabled}))
        self.now = epoch(now)
        self.synced = synced
        self.bus = EventBus()
        self.q = self.bus.subscribe()
        self.display = FakeDisplay()
        self.alerts = AlertEngine(
            SettingsStore(tmp_path / "settings.json"),
            self.bus,
            is_night=lambda: self.night.state != "day",
            clock=lambda: self.now,
        )

        async def synced_fn() -> bool:
            return self.synced

        self.night = NightController(
            lambda: self.settings, self.display, self.alerts, synced_fn, self.bus, clock=lambda: self.now
        )

    def events(self) -> list[dict]:
        out = []
        while not self.q.empty():
            out.append(self.q.get_nowait())
        return out

    def night_states(self) -> list[str]:
        return [e["state"] for e in self.events() if e["type"] == "night"]


async def test_unsynced_clock_never_night(tmp_path):
    rig = Rig(tmp_path, synced=False)
    await rig.night.evaluate()
    assert rig.night.state == "day"
    assert False not in rig.display.calls
    assert {"type": "clock", "synced": False} in rig.events()


async def test_clock_event_only_on_change(tmp_path):
    rig = Rig(tmp_path, synced=False, enabled=False)
    await rig.night.evaluate()
    await rig.night.evaluate()
    rig.synced = True
    await rig.night.evaluate()
    assert [e["synced"] for e in rig.events() if e["type"] == "clock"] == [False, True]


async def test_disabled_is_day(tmp_path):
    rig = Rig(tmp_path, enabled=False)
    await rig.night.evaluate()
    assert rig.night.state == "day"


async def test_uses_the_configured_timezone(tmp_path):
    rig = Rig(tmp_path, now="2026-12-22T23:30")  # 17:30 in New York
    rig.settings = rig.settings.model_copy(update={"timezone": "America/New_York"})
    await rig.night.evaluate()
    assert rig.night.state == "day"


async def test_wake_holds_day_for_300s(tmp_path):
    rig = Rig(tmp_path)
    await rig.night.evaluate()
    assert rig.night.state == "off"
    rig.night.wake()
    assert rig.night.state == "day"
    rig.now += WAKE_SECONDS - 1
    await rig.night.evaluate()
    assert rig.night.state == "day"
    rig.now += 2
    await rig.night.evaluate()
    assert rig.night.state == "off"
    assert rig.night_states() == ["off", "day", "off"]


async def test_clock_jumping_back_does_not_stretch_the_wake(tmp_path):
    rig = Rig(tmp_path, now="2026-12-23T02:00")
    await rig.night.evaluate()
    rig.night.wake()
    rig.now -= 3600
    await rig.night.evaluate()
    assert rig.night.state == "off"


async def test_night_to_day_releases_queue(tmp_path):
    rig = Rig(tmp_path, now="2026-12-23T06:59", action="dim")
    await rig.night.evaluate()
    assert rig.night.state == "dim"
    ev = AlertEvent("a1", "s1", "TEL2-B.ST", "Tele2", "above", 140.0, 141.0, 1.0)
    rig.alerts.night_queue.append(ev)
    await rig.night.evaluate()
    assert rig.alerts.active == []  # still night
    rig.events()
    rig.now = epoch("2026-12-23T07:00")
    await rig.night.evaluate()
    assert rig.night.state == "day" and rig.alerts.active == [ev]
    assert [e["type"] for e in rig.events()] == ["night", "alert_summary"]


async def test_wake_releases_queue(tmp_path):
    rig = Rig(tmp_path)
    await rig.night.evaluate()
    ev = AlertEvent("a1", "s1", "TEL2-B.ST", "Tele2", "above", 140.0, 141.0, 1.0)
    rig.alerts.night_queue.append(ev)
    rig.night.wake()
    assert rig.alerts.active == [ev]
    await rig.night.close()


async def test_off_powers_display(tmp_path):
    rig = Rig(tmp_path)
    await rig.night.evaluate()
    assert rig.display.calls == [False]
    await rig.night.evaluate()
    assert rig.display.calls == [False]  # no repeat while nothing changes
    rig.night.wake()
    await rig.night.close()  # waits for the power task wake() started
    assert rig.display.calls == [False, True]


async def test_wake_while_power_off_is_still_running_turns_it_back_on(tmp_path):
    rig = Rig(tmp_path)
    release = threading.Event()
    real = rig.display.set_power

    def slow(on: bool) -> bool:
        if not on:
            release.wait(5)
        return real(on)

    rig.display.set_power = slow
    evaluating = asyncio.create_task(rig.night.evaluate())
    async with asyncio.timeout(5):
        while rig.night.state != "off":
            await asyncio.sleep(0)
    rig.night.wake()
    release.set()
    await evaluating
    await rig.night.close()
    assert rig.display.calls == [False, True]


async def test_dim_keeps_display_powered(tmp_path):
    rig = Rig(tmp_path, action="dim")
    await rig.night.evaluate()
    assert rig.night.state == "dim" and rig.display.calls == [True]


async def test_failed_power_call_is_retried(tmp_path):
    rig = Rig(tmp_path)
    rig.display.ok = False
    await rig.night.evaluate()
    rig.display.ok = True
    await rig.night.evaluate()
    await rig.night.evaluate()
    assert rig.display.calls == [False, False]


async def test_shutdown_while_off_powers_the_display_on(tmp_path):
    rig = Rig(tmp_path)
    await rig.night.evaluate()
    await rig.night.close()
    assert rig.display.calls == [False, True]


async def test_shutdown_during_an_off_command_ends_with_on(tmp_path):
    rig = Rig(tmp_path)
    entered, release = threading.Event(), threading.Event()
    finished: list[bool] = []

    def slow(on: bool) -> bool:
        if not on:
            entered.set()
            release.wait(5)
        finished.append(on)
        return True

    rig.display.set_power = slow
    task = asyncio.create_task(rig.night.run())
    await until(entered.is_set)

    async def shutdown():  # what the lifespan does
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await rig.night.close()

    stopping = asyncio.create_task(shutdown())
    await asyncio.sleep(0.05)
    assert finished == [] and not stopping.done()  # waits for the command in flight
    release.set()
    await stopping
    assert finished == [False, True]
    assert task.cancelled()


async def test_a_failed_command_leaves_the_power_unknown(tmp_path):
    rig = Rig(tmp_path, now="2026-12-22T12:00")
    await rig.night.evaluate()
    rig.now = epoch("2026-12-22T23:30")
    rig.display.ok = False  # e.g. a timeout: the "off" may or may not have happened
    await rig.night.evaluate()
    rig.display.ok = True
    rig.night.wake()
    await rig.night.close()
    assert rig.display.calls == [True, False, True]


async def test_losing_sync_at_night_powers_the_display_on(tmp_path):
    rig = Rig(tmp_path)
    await rig.night.evaluate()
    assert rig.night.state == "off"
    rig.synced = False
    await rig.night.evaluate()
    assert rig.night.state == "day"
    assert rig.display.calls == [False, True]


async def states_at(rig: Rig, utc_times: list[str]) -> list[str]:
    out = []
    for t in utc_times:
        rig.now = datetime.fromisoformat(t + "+00:00").timestamp()
        await rig.night.evaluate()
        out.append(rig.night.state)
    await rig.night.close()
    return out


async def test_dst_spring_a_start_in_the_skipped_hour_begins_at_three(tmp_path):
    # Stockholm, 2027-03-28: 02:00 CET jumps to 03:00 CEST, so 02:30 never shows on the clock.
    rig = Rig(tmp_path)
    rig.settings = Settings(night=same("02:30", "06:00").model_copy(update={"action": "dim"}))
    assert await states_at(rig, ["2027-03-28T00:59", "2027-03-28T01:00"]) == ["day", "dim"]  # 01:59, 03:00


async def test_dst_autumn_follows_the_wall_clock(tmp_path):
    # Stockholm, 2027-10-31: 03:00 CEST falls back to 02:00 CET. The window is a wall-clock one,
    # so a 23:00-02:30 night ends at the first 02:30 and resumes for the repeated half hour.
    # Accepted: once a year, for 30 minutes.
    rig = Rig(tmp_path)
    rig.settings = Settings(night=same("23:00", "02:30").model_copy(update={"action": "dim"}))
    utc = [
        "2027-10-31T00:29",  # 02:29 CEST
        "2027-10-31T00:30",  # 02:30 CEST
        "2027-10-31T00:59",  # 02:59 CEST
        "2027-10-31T01:00",  # 02:00 CET
        "2027-10-31T01:29",  # 02:29 CET
        "2027-10-31T01:30",  # 02:30 CET
    ]
    assert await states_at(rig, utc) == ["dim", "day", "day", "dim", "dim", "day"]


async def test_run_survives_a_failing_evaluate(tmp_path, monkeypatch):
    rig = Rig(tmp_path)
    monkeypatch.setattr("stockticker.night.EVALUATE_SECONDS", 0)
    seen = []

    async def evaluate():
        seen.append(1)
        if len(seen) == 1:
            raise RuntimeError("boom")

    monkeypatch.setattr(rig.night, "evaluate", evaluate)
    task = asyncio.create_task(rig.night.run())
    for _ in range(20):
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(seen) >= 2


async def until(condition):
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.001)


async def test_saved_settings_apply_without_waiting_for_the_next_round(tmp_path):
    rig = Rig(tmp_path, enabled=False)
    task = asyncio.create_task(rig.night.run())
    try:
        await until(lambda: rig.display.calls == [True])  # the first round is done
        rig.settings = Settings(night=N)
        rig.bus.publish({"type": "settings", "settings": {}})
        await until(lambda: rig.display.calls == [True, False])
        assert rig.night.state == "off"
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert rig.bus._subscribers == [rig.q]  # the loop unsubscribed


# ---- app wiring ---------------------------------------------------------------------


def client_for(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1")


async def test_wake_endpoint_and_state_follow_the_controller(config):
    app = create_app(config, deps=Deps(source=FakeSource(seed=1), clock=lambda: epoch("2026-12-22T23:30")))
    app.state.store.save(Settings(night=N.model_copy(update={"action": "dim"})))
    await app.state.night.evaluate()
    async with client_for(app) as c:
        assert (await c.get("/api/state")).json()["night"] == "dim"
        assert app.state.alerts.is_night() is True
        r = await c.post("/api/display/wake")
        assert r.status_code == 204
        assert (await c.get("/api/state")).json()["night"] == "day"
        assert app.state.alerts.is_night() is False
    await app.state.night.close()


async def test_put_settings_applies_night_mode_at_once(config):
    app = create_app(config, deps=Deps(source=FakeSource(seed=1), clock=lambda: epoch("2026-12-22T23:30")))
    async with app.router.lifespan_context(app), client_for(app) as c:
        await until(lambda: app.state.night.display.calls == [True])
        body = Settings(night=N.model_copy(update={"action": "dim"})).model_dump(mode="json")
        assert (await c.put("/api/settings", json=body)).status_code == 200
        await until(lambda: app.state.night.state == "dim")


async def test_lifespan_exit_while_off_powers_the_display_on(config):
    app = create_app(config, deps=Deps(source=FakeSource(seed=1), clock=lambda: epoch("2026-12-22T23:30")))
    app.state.store.save(Settings(night=N))
    display = app.state.night.display
    async with app.router.lifespan_context(app):
        await until(lambda: display.calls == [False])
    assert display.calls == [False, True]


async def test_fake_hw_uses_fake_display_and_is_always_synced(config):
    def run(args):
        raise AssertionError(f"no commands with fake hardware: {args}")

    app = create_app(config, deps=Deps(source=FakeSource(seed=1), run=run))
    assert isinstance(app.state.night.display, FakeDisplay)
    async with client_for(app) as c:
        assert (await c.get("/api/state")).json()["time_synced"] is True


async def test_real_hw_uses_sway_and_timedatectl(config):
    calls = []

    def run(args):
        calls.append(args[0])
        return CmdResult(0, "no\n", "")

    real = dataclasses.replace(config, fake_hw=False)
    app = create_app(real, deps=Deps(source=FakeSource(seed=1), run=run))
    assert isinstance(app.state.night.display, SwayDisplay)
    async with client_for(app) as c:
        assert (await c.get("/api/state")).json()["time_synced"] is False
    assert calls == ["timedatectl"]


class RecordingWaker:
    instances: list["RecordingWaker"] = []

    def __init__(self, on_touch):
        self.on_touch = on_touch
        self.log: list[str] = []
        RecordingWaker.instances.append(self)

    def start(self):
        self.log.append("start")

    def stop(self):
        self.log.append("stop")


@pytest.mark.parametrize("fake_hw", [True, False])
async def test_lifespan_runs_night_loop_and_touch_waker(config, monkeypatch, fake_hw):
    RecordingWaker.instances = []
    monkeypatch.setattr(app_module, "TouchWaker", RecordingWaker)
    cfg = dataclasses.replace(config, fake_hw=fake_hw)
    app = create_app(cfg, deps=Deps(source=FakeSource(seed=1), run=lambda args: CmdResult(0, "yes\n", "")))
    q = app.state.bus.subscribe()
    async with app.router.lifespan_context(app):
        task = app.state.night_task
        async with asyncio.timeout(5):
            while (await q.get())["type"] != "clock":  # the first evaluate runs at startup
                pass
        assert not task.done()
    assert task.done()
    if fake_hw:
        assert RecordingWaker.instances == []
    else:
        (waker,) = RecordingWaker.instances
        assert waker.log == ["start", "stop"]
        assert waker.on_touch == app.state.night.wake
