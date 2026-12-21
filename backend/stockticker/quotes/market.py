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
        if not isinstance(p, dict):
            continue
        start, end = p.get("start"), p.get("end")
        if not isinstance(start, (int, float)) or not isinstance(end, (int, float)):
            continue  # malformed period from upstream: skip it rather than crash the poller
        if start <= now < end:
            return state  # type: ignore[return-value]
    return "CLOSED"
