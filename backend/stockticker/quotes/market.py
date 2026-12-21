"""Market state from Yahoo's currentTradingPeriod, never from the local clock's idea of opening hours."""
from __future__ import annotations

from .model import MarketState


def market_state(quote_type: str, periods: dict | None, now: float) -> MarketState:
    if quote_type == "CRYPTOCURRENCY":
        return "ALWAYS"
    if not periods:
        return "CLOSED"
    for key, state in (("pre", "PRE"), ("regular", "REGULAR"), ("post", "POST")):
        p = periods.get(key)
        if p and p["start"] <= now < p["end"]:
            return state  # type: ignore[return-value]
    return "CLOSED"
