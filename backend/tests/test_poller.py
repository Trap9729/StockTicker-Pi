from __future__ import annotations

import asyncio
import datetime as dt

import pytest

from stockticker import poller as poller_mod
from stockticker.cache import QuoteCache
from stockticker.events import EventBus
from stockticker.poller import Poller, next_delay
from stockticker.quotes.fake import FakeSource
from stockticker.quotes.model import RateLimited, SourceError
from stockticker.settings import Element, Settings, Stock

# Wednesday 10:00 UTC: Stockholm is open, New York is pre-market, BTC always.
WED = dt.datetime(2026, 12, 23, 10, 0, tzinfo=dt.timezone.utc).timestamp()
SAT = dt.datetime(2026, 12, 26, 10, 0, tzinfo=dt.timezone.utc).timestamp()


class Clock:
    def __init__(self, t: float) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def stock(symbol: str, elements: list[Element] | None = None) -> Stock:
    return Stock(id=symbol, symbol=symbol, name=symbol, elements=elements)


def chart(period: str) -> list[Element]:
    return [Element(type="chart", options={"period": period})]


class CountingSource(FakeSource):
    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self.fetches: list[str] = []
        self.series_calls: list[tuple[str, str]] = []

    async def fetch(self, symbol):
        self.fetches.append(symbol)
        return await super().fetch(symbol)

    async def series(self, symbol, period):
        self.series_calls.append((symbol, period))
        return await super().series(symbol, period)


class Rig:
    def __init__(self, tmp_path, stocks, now=WED):
        self.clock = Clock(now)
        self.settings = Settings(stocks=stocks)
        self.source = CountingSource(clock=self.clock)
        self.cache = QuoteCache(tmp_path / "quotes.json")
        self.bus = EventBus()
        self.q = self.bus.subscribe()
        self.buf: list[dict] = []
        self.calls: list[tuple[str, bool]] = []
        self.poller = Poller(
            self.source,
            lambda: self.settings,
            self.cache,
            self.bus,
            lambda s, q, fresh: self.calls.append((s.symbol, fresh)),
            clock=self.clock,
        )

    def events(self, kind=None):
        """Pop (and return) queued events of one kind, or all; other kinds stay for later calls."""
        while not self.q.empty():
            self.buf.append(self.q.get_nowait())
        taken = [e for e in self.buf if kind is None or e["type"] == kind]
        self.buf = [e for e in self.buf if e not in taken]
        return taken


def test_next_delay():
    s = Settings()
    assert next_delay(s, True, 0, False) == 60 and next_delay(s, False, 0, False) == 900
    assert next_delay(s, True, 2, False) == 240 and next_delay(s, True, 10, False) == 1800
    assert next_delay(s, True, 1, True) == 300
    assert next_delay(s, False, 3, True) == 1800  # backoff already above the 300 s floor


async def test_one_bad_symbol_does_not_block_others(tmp_path):
    r = Rig(tmp_path, [stock("NOPE"), stock("TEL2-B.ST")])
    delay = await r.poller.tick()
    (ev,) = r.events("quotes")
    assert list(ev["quotes"]) == ["TEL2-B.ST"]
    assert r.poller.symbol_errors == {"NOPE": "Okänd ticker"}
    (src,) = r.events("source")
    assert src["symbol_errors"] == {"NOPE": "Okänd ticker"} and src["ok"] is True
    assert r.poller.status.ok and r.poller.status.error is None
    assert r.calls == [("TEL2-B.ST", True)]
    assert delay == 60  # unknown symbol is not a failure; Stockholm is open


async def test_symbol_error_clears_on_success(tmp_path):
    r = Rig(tmp_path, [stock("TEL2-B.ST"), stock("TELIA.ST")])
    r.source.fail_next = SourceError("boom")  # hits the first symbol only
    await r.poller.tick()
    assert r.poller.symbol_errors == {"TEL2-B.ST": "Ingen kontakt med Yahoo"}
    assert r.poller.failures == 0  # TELIA.ST succeeded
    await r.poller.tick()
    assert r.poller.symbol_errors == {}


async def test_failure_keeps_last_quote_and_marks_source_down(tmp_path):
    r = Rig(tmp_path, [stock("TEL2-B.ST")])
    await r.poller.tick()
    old = r.cache.quotes["TEL2-B.ST"]
    assert r.poller.status.ok and r.poller.status.last_ok == WED

    r.clock.t += 60
    r.source.fail_next = SourceError("down")
    r.events()
    delay = await r.poller.tick()
    assert r.cache.quotes["TEL2-B.ST"] is old
    assert not r.poller.status.ok
    assert r.poller.status.error == "Ingen kontakt med Yahoo"
    assert r.poller.status.last_ok == WED
    assert r.poller.failures == 1 and delay == 120
    assert r.events("quotes") == []
    (src,) = r.events("source")
    assert src["ok"] is False and src["error"] == "Ingen kontakt med Yahoo" and src["interval_s"] == 120

    r.clock.t += 120
    await r.poller.tick()  # recovered
    assert r.poller.status.ok and r.poller.failures == 0


async def test_rate_limit_stops_round_and_waits_five_minutes(tmp_path):
    r = Rig(tmp_path, [stock("TEL2-B.ST"), stock("TELIA.ST"), stock("VOLV-B.ST")])
    await r.poller.tick()  # primes the cache so the market is known to be open
    r.source.fetches.clear()
    r.source.fail_next = RateLimited("429")
    delay = await r.poller.tick()
    assert r.source.fetches == ["TEL2-B.ST"]  # the rest were not even tried
    assert delay == 300  # backoff gives 120, the rate-limit floor lifts it to 300
    assert r.poller.status.error == "Yahoo begränsar anropen – väntar"
    assert not r.poller.status.ok


async def test_cold_start_failure_retries_on_open_interval(tmp_path):
    r = Rig(tmp_path, [stock("TEL2-B.ST")])
    r.source.fail_next = SourceError("no network")
    assert await r.poller.tick() == 120  # 60 s * 2, not the closed 900 s * 2


async def test_rate_limit_floor_is_300(tmp_path):
    r = Rig(tmp_path, [stock("TEL2-B.ST")])
    await r.poller.tick()
    r.source.fail_next = RateLimited("429")
    assert await r.poller.tick() == 300


async def test_no_stocks_is_ok_and_idle(tmp_path):
    r = Rig(tmp_path, [])
    delay = await r.poller.tick()
    assert r.poller.status.ok and r.poller.status.error is None
    assert delay == 900
    assert r.events("quotes") == [] and len(r.events("source")) == 1


async def test_closed_markets_use_closed_interval(tmp_path):
    r = Rig(tmp_path, [stock("TEL2-B.ST")], now=SAT)
    assert await r.poller.tick() == 900


async def test_crypto_counts_as_open_on_weekend(tmp_path):
    r = Rig(tmp_path, [stock("BTC-USD")], now=SAT)
    assert await r.poller.tick() == 60


async def test_1d_series_published_for_each_fetched_symbol(tmp_path):
    r = Rig(tmp_path, [stock("NOPE"), stock("TEL2-B.ST"), stock("TELIA.ST")])
    await r.poller.tick()
    got = {(e["series"]["symbol"], e["series"]["period"]) for e in r.events("series")}
    assert got == {("TEL2-B.ST", "1d"), ("TELIA.ST", "1d")}  # none for the failing symbol


async def test_long_series_only_for_used_periods(tmp_path):
    r = Rig(tmp_path, [stock("TEL2-B.ST", chart("1y")), stock("TELIA.ST", chart("1d"))])
    await r.poller.tick()
    assert r.source.series_calls == [("TEL2-B.ST", "1y")]
    evs = r.events("series")
    long_evs = [e for e in evs if e["series"]["period"] != "1d"]
    assert len(long_evs) == 1
    ev = long_evs[0]
    assert ev["series"]["symbol"] == "TEL2-B.ST" and ev["series"]["period"] == "1y"
    assert ("TEL2-B.ST", "1y") in r.cache.series

    r.clock.t += 3599
    await r.poller.tick()
    assert r.source.series_calls == [("TEL2-B.ST", "1y")]  # still fresh

    r.clock.t += 2
    await r.poller.tick()
    assert r.source.series_calls == [("TEL2-B.ST", "1y")] * 2  # now older than 3600 s


async def test_disabled_chart_fetches_no_long_series(tmp_path):
    els = [Element(type="chart", enabled=False, options={"period": "1y"})]
    r = Rig(tmp_path, [stock("TEL2-B.ST", els)])
    await r.poller.tick()
    assert r.source.series_calls == []


async def test_template_chart_period_is_used(tmp_path):
    r = Rig(tmp_path, [stock("TEL2-B.ST")])
    for el in r.settings.template:
        if el.type == "chart":
            el.options["period"] = "5d"
    await r.poller.tick()
    assert r.source.series_calls == [("TEL2-B.ST", "5d")]


async def test_series_failure_does_not_break_round(tmp_path):
    r = Rig(tmp_path, [stock("TEL2-B.ST", chart("1mo"))])

    async def boom(symbol, period):
        raise SourceError("x")

    r.source.series = boom  # type: ignore[method-assign]
    await r.poller.tick()
    assert r.poller.status.ok and ("TEL2-B.ST", "1mo") not in r.cache.series


async def test_on_quote_error_is_contained(tmp_path):
    r = Rig(tmp_path, [stock("TEL2-B.ST")])

    def bad(*a):
        raise RuntimeError("callback bug")

    r.poller.on_quote = bad
    await r.poller.tick()
    assert r.poller.status.ok


async def test_tick_caches_quote_and_flushes_to_disk(tmp_path):
    r = Rig(tmp_path, [stock("TEL2-B.ST")])
    await r.poller.tick()
    assert r.cache.dirty
    r.cache.flush()
    again = QuoteCache(r.cache.path)
    again.load()
    assert again.quotes["TEL2-B.ST"] == r.cache.quotes["TEL2-B.ST"]


async def test_run_survives_tick_crash_and_flushes_on_cancel(tmp_path):
    r = Rig(tmp_path, [stock("TEL2-B.ST")])
    real_get = r.poller.get_settings
    state = {"n": 0}

    def flaky():
        state["n"] += 1
        if state["n"] == 1:
            raise RuntimeError("bug in settings")
        return real_get()

    r.poller.get_settings = flaky
    delays: list[float] = []

    async def fake_sleep(delay):
        delays.append(delay)
        if len(delays) == 2:
            raise asyncio.CancelledError

    r.poller._sleep = fake_sleep  # type: ignore[method-assign]
    with pytest.raises(asyncio.CancelledError):
        await r.poller.run()
    assert delays == [poller_mod.CRASH_DELAY_S, 60]
    assert r.cache.path.exists()  # flushed (first good round and on shutdown)
    assert not r.cache.dirty


async def test_refresh_now_without_loop_ticks_once(tmp_path):
    r = Rig(tmp_path, [stock("TEL2-B.ST")])
    await r.poller.refresh_now()
    assert r.source.fetches == ["TEL2-B.ST"]


async def test_refresh_now_wakes_running_loop(tmp_path):
    r = Rig(tmp_path, [stock("TEL2-B.ST")])
    task = asyncio.create_task(r.poller.run())
    try:
        for _ in range(100):  # first round happens immediately
            await asyncio.sleep(0)
            if r.source.fetches:
                break
        assert r.source.fetches == ["TEL2-B.ST"]
        await r.poller.refresh_now()
        for _ in range(100):
            await asyncio.sleep(0)
            if len(r.source.fetches) == 2:
                break
        assert len(r.source.fetches) == 2
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_concurrent_ticks_are_serialised(tmp_path):
    r = Rig(tmp_path, [stock("TEL2-B.ST"), stock("TELIA.ST")])
    await asyncio.gather(r.poller.tick(), r.poller.tick())
    assert r.source.fetches == ["TEL2-B.ST", "TELIA.ST"] * 2
