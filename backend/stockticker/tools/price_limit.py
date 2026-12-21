"""Price limits ("kursgräns"): fire when the regular-session price crosses a level."""

from __future__ import annotations

import uuid

from ..quotes.model import Quote
from ..settings import PriceLimit, Stock
from .base import AlertEvent


def check_limit(limit: PriceLimit, price: float) -> tuple[bool, PriceLimit]:
    """Return (fired, updated limit). Never mutates `limit`."""
    above = limit.direction == "above"
    if limit.armed:
        crossed = price >= limit.level if above else price <= limit.level
        if crossed:
            return True, limit.model_copy(update={"armed": False})
        return False, limit
    if limit.repeat:
        # Hysteresis: re-arm only once the price has moved back by margin_pct, so a price
        # hovering around the level does not fire over and over.
        m = limit.margin_pct / 100
        back = price < limit.level * (1 - m) if above else price > limit.level * (1 + m)
        if back:
            return False, limit.model_copy(update={"armed": True})
    return False, limit


class PriceLimitTool:
    name = "price_limit"

    def evaluate(self, stock: Stock, quote: Quote) -> tuple[list[AlertEvent], Stock]:
        if quote.price is None:
            return [], stock
        events: list[AlertEvent] = []
        limits: list[PriceLimit] = []
        changed = False
        for lim in stock.limits:
            fired, new = check_limit(lim, quote.price)
            if fired:
                events.append(
                    AlertEvent(
                        id=uuid.uuid4().hex, stock_id=stock.id, symbol=stock.symbol,
                        name=stock.name, direction=lim.direction, level=lim.level,
                        price=quote.price, at=0.0,
                    )
                )
            changed = changed or new != lim
            limits.append(new)
        if not changed:
            return events, stock
        return events, stock.model_copy(update={"limits": limits})
