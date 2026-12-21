"""Alert engine: runs the analysis tools on fresh quotes, persists limit state, publishes alerts.

By day an alert is shown until acked. At night it is queued and shown as one summary when the
night ends (release_night_queue).
"""

from __future__ import annotations

import dataclasses
import time
from typing import Callable

from .events import EventBus
from .quotes.model import Quote
from .settings import Stock
from .settings_store import SettingsStore
from .tools import TOOLS, AlertEvent

__all__ = ["AlertEngine", "AlertEvent"]


class AlertEngine:
    def __init__(
        self,
        store: SettingsStore,
        bus: EventBus,
        is_night: Callable[[], bool],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.store = store
        self.bus = bus
        self.is_night = is_night
        self.clock = clock
        self.active: list[AlertEvent] = []
        self.night_queue: list[AlertEvent] = []

    def on_quote(self, stock: Stock, quote: Quote, fresh: bool) -> None:
        if not fresh:
            return
        # The poller's `stock` is a snapshot from the start of its round; the user may have
        # edited limits (or removed the stock) since, so evaluate against the latest settings.
        current = next((s for s in self.store.current.stocks if s.id == stock.id), None)
        if current is None:
            return
        updated = current
        events: list[AlertEvent] = []
        for tool in TOOLS:
            new_events, updated = tool.evaluate(updated, quote)
            events.extend(new_events)
        if updated != current:
            settings = self.store.current
            saved = settings.model_copy(
                update={"stocks": [updated if s.id == current.id else s for s in settings.stocks]}
            )
            self.store.save(saved)
            # Open settings screens hold a snapshot: tell them `armed` changed.
            self.bus.publish({"type": "settings", "settings": saved.model_dump(mode="json")})
        now = self.clock()
        for ev in events:
            ev = dataclasses.replace(ev, at=now)
            if self.is_night():
                self.night_queue.append(ev)
            else:
                self.active.append(ev)
                self.bus.publish({"type": "alert", "alert": ev.to_json()})

    def ack(self, alert_id: str) -> None:
        remaining = [a for a in self.active if a.id != alert_id]
        if len(remaining) == len(self.active):
            return
        self.active = remaining
        self.bus.publish({"type": "alerts", "active": [a.to_json() for a in self.active]})

    def release_night_queue(self) -> None:
        if not self.night_queue:
            return
        released, self.night_queue = self.night_queue, []
        self.active.extend(released)
        self.bus.publish({"type": "alert_summary", "alerts": [a.to_json() for a in released]})
