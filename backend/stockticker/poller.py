"""Polls every configured stock, backs off when Yahoo struggles, publishes live updates."""
from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

from .cache import QuoteCache
from .events import EventBus
from .quotes.model import Quote, QuoteSource, RateLimited, Series, SourceError, UnknownSymbol
from .settings import Settings, Stock, elements_for

log = logging.getLogger(__name__)

ERR_RATE_LIMITED = "Yahoo begränsar anropen – väntar"
ERR_UNKNOWN = "Okänd ticker"
ERR_OTHER = "Ingen kontakt med Yahoo"

OPEN_STATES = {"PRE", "REGULAR", "POST", "ALWAYS"}  # ALWAYS: crypto moves 24/7
LONG_PERIODS = ("5d", "1mo", "1y")
LONG_SERIES_MAX_AGE_S = 3600
MAX_DELAY_S = 1800
RATE_LIMIT_MIN_DELAY_S = 300
FLUSH_INTERVAL_S = 900
CRASH_DELAY_S = 60  # after a bug in tick(): wait, then try again; never die


def next_delay(settings: Settings, any_open: bool, failures: int, rate_limited: bool) -> float:
    base = settings.refresh.open_s if any_open else settings.refresh.closed_s
    delay = float(base)
    if failures > 0:
        delay = min(base * 2**failures, float(MAX_DELAY_S))
    if rate_limited:
        delay = max(float(RATE_LIMIT_MIN_DELAY_S), delay)
    return delay


def _error_text(err: Exception) -> str:
    if isinstance(err, RateLimited):
        return ERR_RATE_LIMITED
    if isinstance(err, UnknownSymbol):
        return ERR_UNKNOWN
    return ERR_OTHER


@dataclass
class SourceStatus:
    ok: bool = True
    error: str | None = None
    last_ok: float | None = None
    interval_s: float = 0.0


class Poller:
    def __init__(
        self,
        source: QuoteSource,
        get_settings: Callable[[], Settings],
        cache: QuoteCache,
        bus: EventBus,
        on_quote: Callable[[Stock, Quote, bool], None],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.source = source
        self.get_settings = get_settings
        self.cache = cache
        self.bus = bus
        self.on_quote = on_quote
        self.clock = clock
        self.status = SourceStatus()
        self.symbol_errors: dict[str, str] = {}
        self.failures = 0
        self._tick_lock = asyncio.Lock()  # never two rounds at once
        self._wake = asyncio.Event()
        self._running = False
        self._last_flush: float | None = None

    # -- one round ---------------------------------------------------------------------

    async def tick(self) -> float:
        async with self._tick_lock:
            return await self._tick()

    def _long_periods_due(self, settings: Settings, stock: Stock, now: float) -> list[str]:
        used = {
            str(el.options.get("period"))
            for el in elements_for(settings, stock)
            if el.type == "chart" and el.enabled
        }
        due = []
        for period in LONG_PERIODS:
            if period not in used:
                continue
            cached = self.cache.series.get((stock.symbol, period))
            if cached is None or now - cached.fetched_at >= LONG_SERIES_MAX_AGE_S:
                due.append(period)
        return due

    async def _tick(self) -> float:
        settings = self.get_settings()
        now = self.clock()
        fresh: dict[str, Quote] = {}
        errors: dict[str, str] = {}
        error_kinds: Counter[str] = Counter()
        rate_limited = False
        self.symbol_errors = {
            s: e for s, e in self.symbol_errors.items() if any(st.symbol == s for st in settings.stocks)
        }

        for stock in settings.stocks:
            if rate_limited:
                break  # Yahoo said slow down: do not hammer it with the rest of the list
            try:
                quote, day_series = await self.source.fetch(stock.symbol)
            except SourceError as e:
                rate_limited = isinstance(e, RateLimited)
                msg = _error_text(e)
                errors[stock.symbol] = msg
                error_kinds[msg] += 1
                log.warning("fetch %s failed: %s (%r)", stock.symbol, msg, e)
                continue
            except Exception as e:  # a source bug must not take the other symbols down
                errors[stock.symbol] = ERR_OTHER
                error_kinds[ERR_OTHER] += 1
                log.exception("fetch %s crashed: %r", stock.symbol, e)
                continue
            self.cache.put_quote(quote)
            self.cache.put_series(day_series)
            # The default chart (1d) must update live; the frontend only gets data via SSE.
            self.bus.publish({"type": "series", "series": day_series.to_json()})
            fresh[stock.symbol] = quote
            self.symbol_errors.pop(stock.symbol, None)
            try:
                self.on_quote(stock, quote, True)
            except Exception:
                log.exception("on_quote failed for %s", stock.symbol)

        self.symbol_errors.update(errors)

        # Long series: only for periods an enabled chart uses, at most hourly.
        if not rate_limited:
            for stock in settings.stocks:
                if stock.symbol in errors or stock.symbol not in fresh:
                    continue
                for period in self._long_periods_due(settings, stock, now):
                    try:
                        series: Series = await self.source.series(stock.symbol, period)
                    except RateLimited:
                        rate_limited = True
                        error_kinds[ERR_RATE_LIMITED] += 1
                        break
                    except Exception as e:
                        log.warning("series %s %s failed: %r", stock.symbol, period, e)
                        continue
                    self.cache.put_series(series)
                    self.bus.publish({"type": "series", "series": series.to_json()})
                if rate_limited:
                    break

        if fresh:
            self.failures = 0
            self.bus.publish({"type": "quotes", "quotes": {s: q.to_json() for s, q in fresh.items()}})
        elif settings.stocks:
            # Unknown symbols alone are a settings problem, not a source outage.
            if set(error_kinds) - {ERR_UNKNOWN}:
                self.failures += 1
        else:
            self.failures = 0

        ok = bool(fresh) or not settings.stocks
        error: str | None = None
        if not ok:
            if rate_limited:
                error = ERR_RATE_LIMITED
            elif error_kinds:
                error = error_kinds.most_common(1)[0][0]
            else:
                error = ERR_OTHER
        # A stock we have never heard from counts as open (so a cold start without network
        # retries on the short interval) unless Yahoo says the ticker does not exist.
        any_open = any(
            q.market_state in OPEN_STATES
            if (q := self.cache.quotes.get(s.symbol)) is not None
            else self.symbol_errors.get(s.symbol) != ERR_UNKNOWN
            for s in settings.stocks
        )
        delay = next_delay(settings, any_open, self.failures, rate_limited)
        self.status = SourceStatus(
            ok=ok,
            error=error,
            last_ok=now if ok and settings.stocks else self.status.last_ok,
            interval_s=delay,
        )
        self.bus.publish(
            {
                "type": "source",
                "ok": self.status.ok,
                "error": self.status.error,
                "last_ok": self.status.last_ok,
                "interval_s": self.status.interval_s,
                "symbol_errors": dict(self.symbol_errors),
            }
        )
        return delay

    # -- loop --------------------------------------------------------------------------

    async def _sleep(self, delay: float) -> None:
        """Sleep, but wake early when refresh_now() asks for a round."""
        try:
            await asyncio.wait_for(self._wake.wait(), timeout=delay)
        except asyncio.TimeoutError:
            pass
        self._wake.clear()

    def _flush_if_due(self, force: bool = False) -> None:
        now = time.monotonic()
        if force or self._last_flush is None or now - self._last_flush >= FLUSH_INTERVAL_S:
            try:
                self.cache.flush()
            except Exception:
                log.exception("cache flush failed")
            self._last_flush = now

    async def run(self) -> None:
        self._running = True
        try:
            while True:
                try:
                    delay = await self.tick()
                    self._flush_if_due()
                except Exception:
                    log.exception("poll round crashed; retrying in %s s", CRASH_DELAY_S)
                    delay = CRASH_DELAY_S
                await self._sleep(delay)
        finally:
            self._running = False
            self._flush_if_due(force=True)

    async def refresh_now(self) -> None:
        if self._running:
            self._wake.set()  # the loop runs the round; avoids two concurrent ticks
        else:
            await self.tick()
