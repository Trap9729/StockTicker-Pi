"""Change calculation. Crypto trades 24/7 so "previous close" is meaningless: use the price 24 h ago."""
from __future__ import annotations

from .model import SeriesPoint

DAY_S = 86400
# A 24 h reference older/newer than this from the target is too far off to be honest.
MAX_REF_GAP_S = 7200


def compute_change(
    quote_type: str,
    price: float | None,
    prev_close: float | None,
    points: list[SeriesPoint],
    now: float,
) -> tuple[float | None, float | None]:
    if price is None:
        return None, None
    if quote_type == "CRYPTOCURRENCY":
        ref = _price_24h_ago(points, now)
    else:
        ref = prev_close
    if ref is None or ref == 0:
        return None, None
    diff = price - ref
    return diff, diff / ref * 100


def _price_24h_ago(points: list[SeriesPoint], now: float) -> float | None:
    if not points:
        return None
    target = now - DAY_S
    best = min(points, key=lambda p: abs(p.t - target))
    if abs(best.t - target) > MAX_REF_GAP_S:
        return None
    return best.price
