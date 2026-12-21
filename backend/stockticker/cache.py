"""Last-good quotes and series, kept on /data so a reboot or power cut still shows prices."""
from __future__ import annotations

import json
import logging
from pathlib import Path

from .atomic import atomic_write_json
from .quotes.model import Quote, Series

log = logging.getLogger(__name__)


class QuoteCache:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.quotes: dict[str, Quote] = {}
        self.series: dict[tuple[str, str], Series] = {}
        self.dirty = False

    def load(self) -> None:
        """Never raises: a torn or garbage file only means we start with an empty cache."""
        self.quotes = {}
        self.series = {}
        self.dirty = False
        try:
            raw = json.loads(self.path.read_bytes().decode("utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:  # ValueError covers JSON and unicode errors
            log.warning("quote cache unreadable, starting empty: %s", e)
            return
        if not isinstance(raw, dict):
            log.warning("quote cache has wrong shape, starting empty")
            return
        quotes = raw.get("quotes")
        if isinstance(quotes, dict):
            for symbol, d in quotes.items():
                try:
                    self.quotes[symbol] = Quote.from_json(d)
                except (TypeError, KeyError, ValueError):
                    log.warning("skipping bad cached quote %r", symbol)
        series = raw.get("series")
        if isinstance(series, list):
            for d in series:
                try:
                    s = Series.from_json(d)
                except (TypeError, KeyError, ValueError):
                    log.warning("skipping bad cached series")
                    continue
                self.series[(s.symbol, s.period)] = s

    def flush(self) -> None:
        if not self.dirty:
            return
        atomic_write_json(
            self.path,
            {
                "quotes": {sym: q.to_json() for sym, q in self.quotes.items()},
                "series": [s.to_json() for s in self.series.values()],
            },
        )
        self.dirty = False

    def put_quote(self, q: Quote) -> None:
        self.quotes[q.symbol] = q
        self.dirty = True

    def put_series(self, s: Series) -> None:
        self.series[(s.symbol, s.period)] = s
        self.dirty = True
