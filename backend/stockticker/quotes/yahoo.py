"""Yahoo Finance quote source on plain httpx (the spike showed no cookie/crumb is needed).

`parse_chart` / `parse_search` are pure and tolerant: Yahoo omits fields (no `open` before the
session, crypto without 52-week values) and sends `null` candles, and none of that may raise.
Only a genuinely unknown symbol raises `UnknownSymbol`.
"""
from __future__ import annotations

import math
import time
from typing import Callable

import httpx

from .change import compute_change
from .market import market_state
from .model import (
    Quote,
    RateLimited,
    SearchHit,
    Series,
    SeriesPoint,
    SourceError,
    UnknownSymbol,
)

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
SEARCH_URL = "https://query2.finance.yahoo.com/v1/finance/search"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TIMEOUT_S = 15.0
SEARCH_TYPES = {"EQUITY", "ETF", "CRYPTOCURRENCY", "INDEX", "MUTUALFUND"}
MAX_HITS = 8

# period -> (range, interval) for `series`
SERIES_PARAMS = {
    "5d": ("5d", "30m"),
    "1mo": ("1mo", "1d"),
    "1y": ("1y", "1d"),
}


def _num(v: object) -> float | None:
    """A finite number or None (bool, str, NaN, inf, None all become None)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if math.isfinite(f) else None


def _str(v: object) -> str | None:
    return v if isinstance(v, str) and v else None


def _dict(v: object) -> dict:
    return v if isinstance(v, dict) else {}


def _list(v: object) -> list:
    return v if isinstance(v, list) else []


def _candles(result: dict) -> list[tuple[int, float | None, float | None]]:
    """(t, open, close) per candle; candles without a usable timestamp are dropped,
    null opens/closes stay None so each consumer can skip them independently."""
    ts = _list(result.get("timestamp"))
    q = _dict((_list(_dict(result.get("indicators")).get("quote")) or [{}])[0])
    opens, closes = _list(q.get("open")), _list(q.get("close"))
    out: list[tuple[int, float | None, float | None]] = []
    for i, t in enumerate(ts):
        tf = _num(t)
        if tf is None:
            continue
        o = _num(opens[i]) if i < len(opens) else None
        c = _num(closes[i]) if i < len(closes) else None
        out.append((int(tf), o, c))
    return out


def _result(payload: object) -> dict:
    chart = _dict(_dict(payload).get("chart"))
    err = _dict(chart.get("error"))
    if err.get("code") == "Not Found":
        raise UnknownSymbol(str(err.get("description") or "Not Found"))
    results = _list(chart.get("result"))
    if not results or not isinstance(results[0], dict):
        raise UnknownSymbol("empty chart result")
    return results[0]


def parse_chart(symbol: str, payload: dict, now: float) -> tuple[Quote, Series]:
    result = _result(payload)
    meta = _dict(result.get("meta"))
    candles = _candles(result)

    points = [SeriesPoint(t=t, price=c) for t, _, c in candles if c is not None]
    price = _num(meta.get("regularMarketPrice"))
    prev_close = _num(meta.get("previousClose"))
    if prev_close is None:
        prev_close = _num(meta.get("chartPreviousClose"))
    quote_type = _str(meta.get("instrumentType")) or "EQUITY"

    periods = _dict(meta.get("currentTradingPeriod")) or None
    state = market_state(quote_type, periods, now)
    regular = _dict(_dict(periods).get("regular"))
    reg_start, reg_end = _num(regular.get("start")), _num(regular.get("end"))

    open_ = None
    if reg_start is not None:
        for t, o, _ in candles:
            if t >= reg_start and o is not None:
                open_ = o
                break

    ext_price = ext_pct = None
    if state == "POST" and reg_end is not None:
        post = [c for t, _, c in candles if t >= reg_end and c is not None]
        if post and price:
            ext_price = post[-1]
            ext_pct = (ext_price - price) / price * 100
    elif state == "PRE" and reg_start is not None:
        pre = [c for t, _, c in candles if t < reg_start and c is not None]
        if pre and prev_close:
            ext_price = pre[-1]
            ext_pct = (ext_price - prev_close) / prev_close * 100

    change_abs, change_pct = compute_change(quote_type, price, prev_close, points, now)

    delay = _num(meta.get("exchangeDataDelayedBy"))
    delay_min = int(delay) if delay is not None and delay > 0 else None
    volume = _num(meta.get("regularMarketVolume"))

    quote = Quote(
        symbol=symbol,
        name=_str(meta.get("longName")) or _str(meta.get("shortName")) or symbol,
        currency=_str(meta.get("currency")),
        quote_type=quote_type,
        price=price,
        change_abs=change_abs,
        change_pct=change_pct,
        open=open_,
        prev_close=prev_close,
        day_high=_num(meta.get("regularMarketDayHigh")),
        day_low=_num(meta.get("regularMarketDayLow")),
        volume=int(volume) if volume is not None else None,
        high_52w=_num(meta.get("fiftyTwoWeekHigh")),
        low_52w=_num(meta.get("fiftyTwoWeekLow")),
        market_state=state,
        exchange=_str(meta.get("exchangeName")),
        exchange_tz=_str(meta.get("exchangeTimezoneName")),
        delay_min=delay_min,
        ext_price=ext_price,
        ext_change_pct=ext_pct,
        fetched_at=now,
    )
    return quote, Series(symbol=symbol, period="1d", points=points, fetched_at=now)


def parse_search(payload: dict) -> list[SearchHit]:
    hits: list[SearchHit] = []
    for item in _list(_dict(payload).get("quotes")):
        item = _dict(item)
        symbol, qtype = _str(item.get("symbol")), item.get("quoteType")
        if symbol is None or qtype not in SEARCH_TYPES:
            continue
        name = _str(item.get("longname")) or _str(item.get("shortname")) or symbol
        exchange = _str(item.get("exchDisp")) or _str(item.get("exchange")) or ""
        hits.append(SearchHit(symbol=symbol, name=name, exchange=exchange, quote_type=qtype))
        if len(hits) >= MAX_HITS:
            break
    return hits


class YahooSource:
    def __init__(self, client: httpx.AsyncClient, clock: Callable[[], float] = time.time):
        self._client = client
        self._clock = clock
        # last quote_type seen per symbol: crypto needs a 2d range to find the price 24 h ago
        self._types: dict[str, str] = {}

    async def _get_json(self, url: str, params: dict[str, str]) -> dict:
        try:
            resp = await self._client.get(
                url, params=params, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT_S
            )
        except httpx.HTTPError as e:
            raise SourceError(f"network error: {e!r}") from e
        if resp.status_code == 429:
            raise RateLimited("HTTP 429")
        if resp.status_code == 404:
            raise UnknownSymbol("HTTP 404")
        if resp.status_code != 200:
            raise SourceError(f"HTTP {resp.status_code}")
        try:
            data = resp.json()
        except ValueError as e:
            raise SourceError("invalid JSON") from e
        if not isinstance(data, dict):
            raise SourceError("unexpected JSON shape")
        return data

    async def _chart(self, symbol: str, rng: str, interval: str) -> dict:
        return await self._get_json(
            CHART_URL.format(symbol=symbol),
            {"range": rng, "interval": interval, "includePrePost": "true"},
        )

    async def fetch(self, symbol: str) -> tuple[Quote, Series]:
        crypto_known = self._types.get(symbol) == "CRYPTOCURRENCY"
        if crypto_known:
            payload = await self._chart(symbol, "2d", "15m")
        else:
            payload = await self._chart(symbol, "1d", "5m")
        quote, series = parse_chart(symbol, payload, self._clock())
        self._types[symbol] = quote.quote_type
        if quote.quote_type == "CRYPTOCURRENCY" and not crypto_known:
            payload = await self._chart(symbol, "2d", "15m")
            quote, series = parse_chart(symbol, payload, self._clock())
        return quote, series

    async def series(self, symbol: str, period: str) -> Series:
        params = SERIES_PARAMS.get(period)
        if params is None:
            raise SourceError(f"unsupported period {period!r}")
        payload = await self._chart(symbol, *params)
        _, s = parse_chart(symbol, payload, self._clock())
        s.period = period  # type: ignore[assignment]
        return s

    async def search(self, text: str) -> list[SearchHit]:
        payload = await self._get_json(
            SEARCH_URL, {"q": text, "quotesCount": str(MAX_HITS), "newsCount": "0"}
        )
        return parse_search(payload)
