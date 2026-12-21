"""Deterministic in-memory QuoteSource for tests and offline development (STOCKTICKER_FAKE)."""
from __future__ import annotations

import datetime as dt
import random
import time
from collections.abc import Callable
from dataclasses import dataclass

from .change import compute_change
from .market import market_state
from .model import (
    Quote,
    SearchHit,
    Series,
    SeriesPoint,
    SourceError,
    UnknownSymbol,
)


@dataclass(frozen=True)
class _Spec:
    name: str
    currency: str
    quote_type: str
    exchange: str
    tz: str
    base: float
    # Regular/pre/post session as UTC hours (start, end); None = trades 24/7.
    sessions: dict[str, tuple[float, float]] | None


_STO = {"pre": (7.0, 8.0), "regular": (8.0, 16.5), "post": (16.5, 17.5)}
_NY = {"pre": (9.0, 14.5), "regular": (14.5, 21.0), "post": (21.0, 24.0)}

_SPECS: dict[str, _Spec] = {
    "TEL2-B.ST": _Spec("Tele2 AB ser. B", "SEK", "EQUITY", "STO", "Europe/Stockholm", 132.4, _STO),
    "TELIA.ST": _Spec("Telia Company AB", "SEK", "EQUITY", "STO", "Europe/Stockholm", 36.8, _STO),
    "VOLV-B.ST": _Spec("Volvo AB ser. B", "SEK", "EQUITY", "STO", "Europe/Stockholm", 285.2, _STO),
    "ERIC-B.ST": _Spec("Telefonaktiebolaget LM Ericsson ser. B", "SEK", "EQUITY", "STO", "Europe/Stockholm", 88.6, _STO),
    "BTC-USD": _Spec("Bitcoin USD", "USD", "CRYPTOCURRENCY", "CCC", "UTC", 67000.0, None),
    "AAPL": _Spec("Apple Inc.", "USD", "EQUITY", "NMS", "America/New_York", 232.5, _NY),
}

# period -> (number of points, total span in seconds)
_PERIODS: dict[str, tuple[int, int]] = {
    "1d": (96, 86400),
    "5d": (120, 5 * 86400),
    "1mo": (22, 30 * 86400),
    "1y": (252, 365 * 86400),
}


class FakeSource:
    def __init__(self, seed: int = 1, clock: Callable[[], float] = time.time) -> None:
        self._seed = seed
        self._clock = clock
        # Tests set this; the next fetch/series/search raises it once and clears it.
        self.fail_next: SourceError | None = None

    def _maybe_fail(self) -> None:
        if self.fail_next is not None:
            err, self.fail_next = self.fail_next, None
            raise err

    def _spec(self, symbol: str) -> _Spec:
        spec = _SPECS.get(symbol)
        if spec is None:
            raise UnknownSymbol(symbol)
        return spec

    def _build_series(self, symbol: str, spec: _Spec, period: str, now: float) -> Series:
        if period not in _PERIODS:
            raise SourceError(f"unsupported period {period!r}")
        n, span = _PERIODS[period]
        rng = random.Random(f"{self._seed}:{symbol}:{period}")
        price = spec.base
        step = span / n
        points = []
        for i in range(n):
            price = max(price * (1 + rng.uniform(-0.004, 0.004)), 0.01)
            points.append(SeriesPoint(t=int(now - (n - 1 - i) * step), price=round(price, 4)))
        return Series(symbol=symbol, period=period, points=points, fetched_at=now)  # type: ignore[arg-type]

    @staticmethod
    def _periods(spec: _Spec, now: float) -> dict | None:
        if spec.sessions is None:
            return None
        day = dt.datetime.fromtimestamp(now, dt.timezone.utc)
        if day.weekday() >= 5:
            return {}  # weekend: every period is "not now" -> CLOSED
        midnight = day.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        return {
            k: {"start": midnight + a * 3600, "end": midnight + b * 3600}
            for k, (a, b) in spec.sessions.items()
        }

    async def fetch(self, symbol: str) -> tuple[Quote, Series]:
        self._maybe_fail()
        spec = self._spec(symbol)
        now = self._clock()
        ser = self._build_series(symbol, spec, "1d", now)
        prices = [p.price for p in ser.points]
        price = prices[-1]
        prev_close = round(prices[0] * 0.998, 4)
        state = market_state(spec.quote_type, self._periods(spec, now), now)
        change_abs, change_pct = compute_change(spec.quote_type, price, prev_close, ser.points, now)
        quote = Quote(
            symbol=symbol,
            name=spec.name,
            currency=spec.currency,
            quote_type=spec.quote_type,
            price=price,
            change_abs=change_abs,
            change_pct=change_pct,
            open=prices[0],
            prev_close=prev_close,
            day_high=max(prices),
            day_low=min(prices),
            volume=1_000_000 + int(abs(price) * 100) % 500_000,
            high_52w=round(max(prices) * 1.3, 4),
            low_52w=round(min(prices) * 0.7, 4),
            market_state=state,
            exchange=spec.exchange,
            exchange_tz=spec.tz,
            delay_min=0 if spec.quote_type == "CRYPTOCURRENCY" else 15,
            ext_price=None,
            ext_change_pct=None,
            fetched_at=now,
        )
        return quote, ser

    async def series(self, symbol: str, period: str) -> Series:
        self._maybe_fail()
        spec = self._spec(symbol)
        return self._build_series(symbol, spec, period, self._clock())

    async def search(self, text: str) -> list[SearchHit]:
        self._maybe_fail()
        needle = text.strip().lower()
        if not needle:
            return []
        return [
            SearchHit(symbol=sym, name=s.name, exchange=s.exchange, quote_type=s.quote_type)
            for sym, s in _SPECS.items()
            if needle in sym.lower() or needle in s.name.lower()
        ]
