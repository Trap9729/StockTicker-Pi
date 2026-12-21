"""Shared types for analysis tools. Kept apart from alerts.py/price_limit.py to avoid import cycles."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Protocol

from ..quotes.model import Quote
from ..settings import Stock


@dataclass
class AlertEvent:
    id: str
    stock_id: str
    symbol: str
    name: str
    direction: str
    level: float
    price: float
    at: float

    def to_json(self) -> dict:
        return asdict(self)


class Tool(Protocol):
    """An analysis tool. Returns the alerts it raised and the (possibly updated) stock.

    Tools must not mutate `stock`; return a copy via model_copy. `AlertEvent.at` is stamped
    by the engine, so tools may leave it at 0.0.
    """

    name: str

    def evaluate(self, stock: Stock, quote: Quote) -> tuple[list[AlertEvent], Stock]: ...
