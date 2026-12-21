"""Quote data types and the QuoteSource protocol shared by Yahoo, fake source, poller and API."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Literal, Protocol

# ALWAYS = 24/7 markets (crypto); CLOSED also covers "unknown" (no trading periods).
MarketState = Literal["PRE", "REGULAR", "POST", "CLOSED", "ALWAYS"]
Period = Literal["1d", "5d", "1mo", "1y"]


class SourceError(Exception):
    """A quote source could not deliver data."""


class RateLimited(SourceError):
    """The upstream asked us to slow down (HTTP 429 or similar)."""


class UnknownSymbol(SourceError):
    """The symbol does not exist upstream."""


@dataclass
class Quote:
    symbol: str
    name: str
    currency: str | None
    quote_type: str
    price: float | None
    change_abs: float | None
    change_pct: float | None
    open: float | None
    prev_close: float | None
    day_high: float | None
    day_low: float | None
    volume: int | None
    high_52w: float | None
    low_52w: float | None
    market_state: MarketState
    exchange: str | None
    exchange_tz: str | None
    delay_min: int | None
    ext_price: float | None
    ext_change_pct: float | None
    fetched_at: float

    def to_json(self) -> dict:
        return asdict(self)

    @classmethod
    def from_json(cls, d: dict) -> Quote:
        return cls(**d)


@dataclass
class SeriesPoint:
    t: int
    price: float


@dataclass
class Series:
    symbol: str
    period: Period
    points: list[SeriesPoint]
    fetched_at: float

    def to_json(self) -> dict:
        return {
            "symbol": self.symbol,
            "period": self.period,
            "points": [{"t": p.t, "price": p.price} for p in self.points],
            "fetched_at": self.fetched_at,
        }

    @classmethod
    def from_json(cls, d: dict) -> Series:
        return cls(
            symbol=d["symbol"],
            period=d["period"],
            points=[SeriesPoint(t=p["t"], price=p["price"]) for p in d["points"]],
            fetched_at=d["fetched_at"],
        )


@dataclass
class SearchHit:
    symbol: str
    name: str
    exchange: str
    quote_type: str


class QuoteSource(Protocol):
    async def fetch(self, symbol: str) -> tuple[Quote, Series]:
        """Quote plus the "1d" series (for crypto: the last 24 h)."""
        ...

    async def series(self, symbol: str, period: str) -> Series: ...

    async def search(self, text: str) -> list[SearchHit]: ...
