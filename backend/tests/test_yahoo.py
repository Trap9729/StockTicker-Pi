from __future__ import annotations

import copy
import json
from pathlib import Path

import httpx
import pytest

from stockticker.quotes.model import RateLimited, SourceError, UnknownSymbol
from stockticker.quotes.yahoo import (
    CHART_URL,
    SEARCH_URL,
    USER_AGENT,
    YahooSource,
    parse_chart,
    parse_search,
)

FIXTURES = Path(__file__).parent / "fixtures"
ALLOWED = {"EQUITY", "ETF", "CRYPTOCURRENCY", "INDEX", "MUTUALFUND"}


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text("utf-8"))


def meta_time(name: str) -> int:
    return load(name)["chart"]["result"][0]["meta"]["regularMarketTime"]


# Fixed clocks derived from each capture, never the wall clock.
TEL2_NOW = meta_time("chart_tel2.json")
BTC_NOW = meta_time("chart_btc_2d.json")
AAPL_NOW = meta_time("chart_aapl_post.json")


def test_constants():
    assert CHART_URL.startswith("https://query1.finance.yahoo.com/v8/finance/chart/")
    assert SEARCH_URL.startswith("https://query2.finance.yahoo.com/v1/finance/search")
    assert "Mozilla" in USER_AGENT


def test_parse_tel2():
    q, s = parse_chart("TEL2-B.ST", load("chart_tel2.json"), now=TEL2_NOW)
    assert q.currency == "SEK" and q.quote_type == "EQUITY"
    assert q.price > 0 and q.prev_close > 0
    assert q.change_pct is not None and q.open is not None
    assert q.exchange and q.exchange_tz
    assert q.delay_min is None
    assert s.period == "1d" and s.points
    assert all(p.price is not None for p in s.points)


def test_parse_btc_is_crypto_24h():
    q, s = parse_chart("BTC-USD", load("chart_btc_2d.json"), now=BTC_NOW)
    assert q.quote_type == "CRYPTOCURRENCY"
    assert q.market_state == "ALWAYS" and q.change_pct is not None
    assert s.points


def test_parse_aapl_post_has_extended():
    # SYNTHETIC post state: the capture was taken during the US regular session (ruling R8),
    # so move regular.end / post.start before the last few candles and put `now` inside post.
    p = load("chart_aapl_post.json")
    res = p["chart"]["result"][0]
    cut = 1797877000
    res["meta"]["currentTradingPeriod"]["regular"]["end"] = cut
    res["meta"]["currentTradingPeriod"]["post"]["start"] = cut
    q, _ = parse_chart("AAPL", p, now=AAPL_NOW)
    assert q.market_state == "POST"
    assert q.ext_price is not None and q.ext_change_pct is not None
    last_close = [c for c in res["indicators"]["quote"][0]["close"] if c is not None][-1]
    assert q.ext_price == last_close
    expected = (q.ext_price - q.price) / q.price * 100
    assert q.ext_change_pct == pytest.approx(expected)


def test_parse_aapl_pre_has_extended():
    # SYNTHETIC pre state: move regular.start (and pre.end) after some candles, now before it.
    p = load("chart_aapl_post.json")
    res = p["chart"]["result"][0]
    start = 1797850000
    assert res["timestamp"][0] < start < res["timestamp"][-1]
    res["meta"]["currentTradingPeriod"]["regular"]["start"] = start
    res["meta"]["currentTradingPeriod"]["pre"]["end"] = start
    q, _ = parse_chart("AAPL", p, now=start - 60)
    assert q.market_state == "PRE"
    assert q.ext_price is not None and q.ext_change_pct is not None
    expected = (q.ext_price - q.prev_close) / q.prev_close * 100
    assert q.ext_change_pct == pytest.approx(expected)
    # the open must come from the regular session only (none of the candles >= start counts as pre)
    assert q.open is not None


def test_regular_session_has_no_extended():
    q, _ = parse_chart("AAPL", load("chart_aapl_post.json"), now=AAPL_NOW)
    assert q.market_state == "REGULAR"
    assert q.ext_price is None and q.ext_change_pct is None


def test_invalid_symbol_raises():
    with pytest.raises(UnknownSymbol):
        parse_chart("NOSUCH.ST", load("chart_invalid.json"), now=0)


def test_empty_result_raises():
    with pytest.raises(UnknownSymbol):
        parse_chart("X", {"chart": {"result": [], "error": None}}, now=0)


def test_missing_fields_become_none():
    p = load("chart_tel2.json")
    m = p["chart"]["result"][0]["meta"]
    for k in ("fiftyTwoWeekHigh", "fiftyTwoWeekLow", "regularMarketVolume", "previousClose"):
        m.pop(k, None)
    opens = p["chart"]["result"][0]["indicators"]["quote"][0]["open"]
    p["chart"]["result"][0]["indicators"]["quote"][0]["open"] = [None] * 3 + opens[3:]
    q, _ = parse_chart("TEL2-B.ST", p, now=TEL2_NOW)
    assert q.high_52w is None and q.volume is None and q.price is not None


def test_all_meta_none_never_raises():
    p = load("chart_tel2.json")
    res = p["chart"]["result"][0]
    res["meta"] = {k: None for k in res["meta"]}
    q, s = parse_chart("TEL2-B.ST", p, now=TEL2_NOW)
    assert q.price is None and q.name == "TEL2-B.ST" and q.market_state == "CLOSED"
    assert q.change_pct is None and q.ext_price is None


def test_missing_meta_and_indicators_never_raises():
    q, s = parse_chart("X", {"chart": {"result": [{}], "error": None}}, now=0)
    assert q.price is None and s.points == []


def test_null_candles_are_skipped():
    p = load("chart_tel2.json")
    res = p["chart"]["result"][0]
    n = len(res["timestamp"])
    full = len([c for c in res["indicators"]["quote"][0]["close"] if c is not None])
    res["indicators"]["quote"][0]["close"][5] = None
    res["indicators"]["quote"][0]["close"][-1] = None
    res["timestamp"][7] = None
    _, s = parse_chart("TEL2-B.ST", p, now=TEL2_NOW)
    assert len(s.points) <= full - 2 and n > len(s.points)
    assert all(isinstance(pt.t, int) and isinstance(pt.price, float) for pt in s.points)


def test_delay_field_read_when_present():
    p = load("chart_tel2.json")
    p["chart"]["result"][0]["meta"]["exchangeDataDelayedBy"] = 15
    q, _ = parse_chart("TEL2-B.ST", p, now=TEL2_NOW)
    assert q.delay_min == 15
    p["chart"]["result"][0]["meta"]["exchangeDataDelayedBy"] = 0
    q, _ = parse_chart("TEL2-B.ST", p, now=TEL2_NOW)
    assert q.delay_min is None


def test_parse_search_filters():
    hits = parse_search(load("search_telia.json"))
    assert hits and all(h.quote_type in ALLOWED for h in hits) and len(hits) <= 8


def test_parse_search_drops_other_types_and_caps():
    quotes = [{"symbol": f"E{i}", "quoteType": "EQUITY", "shortname": f"n{i}", "exchange": "STO"} for i in range(12)]
    quotes.insert(0, {"symbol": "OPT", "quoteType": "OPTION", "exchange": "X"})
    quotes.insert(1, {"quoteType": "EQUITY"})  # no symbol
    hits = parse_search({"quotes": quotes})
    assert len(hits) == 8 and all(h.symbol.startswith("E") for h in hits)
    assert parse_search({}) == []


# --- HTTP ---------------------------------------------------------------


def make_source(handler) -> tuple[YahooSource, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return YahooSource(client, clock=lambda: TEL2_NOW), client


def json_response(name: str, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=load(name))


async def test_fetch_ok_and_request_shape():
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return json_response("chart_tel2.json")

    src, client = make_source(handler)
    async with client:
        q, s = await src.fetch("TEL2-B.ST")
    assert q.price > 0 and s.period == "1d"
    req = seen[0]
    assert "TEL2-B.ST" in req.url.path
    assert req.url.params["range"] == "1d" and req.url.params["interval"] == "5m"
    assert req.url.params["includePrePost"] == "true"
    assert req.headers["user-agent"] == USER_AGENT


async def test_429_maps_to_rate_limited():
    src, client = make_source(lambda r: httpx.Response(429))
    async with client:
        with pytest.raises(RateLimited):
            await src.fetch("TEL2-B.ST")


async def test_404_maps_to_unknown_symbol():
    src, client = make_source(lambda r: json_response("chart_invalid.json", 404))
    async with client:
        with pytest.raises(UnknownSymbol):
            await src.fetch("NOSUCH.ST")


async def test_200_with_not_found_body_maps_to_unknown_symbol():
    src, client = make_source(lambda r: json_response("chart_invalid.json", 200))
    async with client:
        with pytest.raises(UnknownSymbol):
            await src.fetch("NOSUCH.ST")


async def test_500_maps_to_source_error():
    src, client = make_source(lambda r: httpx.Response(500))
    async with client:
        with pytest.raises(SourceError) as ei:
            await src.fetch("TEL2-B.ST")
    assert not isinstance(ei.value, (RateLimited, UnknownSymbol))


async def test_network_error_maps_to_source_error():
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=req)

    src, client = make_source(handler)
    async with client:
        with pytest.raises(SourceError):
            await src.fetch("TEL2-B.ST")


async def test_timeout_maps_to_source_error():
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=req)

    src, client = make_source(handler)
    async with client:
        with pytest.raises(SourceError):
            await src.fetch("TEL2-B.ST")


async def test_bad_json_maps_to_source_error():
    src, client = make_source(lambda r: httpx.Response(200, content=b"<html>nope</html>"))
    async with client:
        with pytest.raises(SourceError):
            await src.fetch("TEL2-B.ST")


async def test_first_crypto_fetch_refetches_2d():
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return json_response("chart_btc_2d.json")

    src = YahooSource(httpx.AsyncClient(transport=httpx.MockTransport(handler)), clock=lambda: BTC_NOW)
    q, s = await src.fetch("BTC-USD")
    assert len(seen) == 2
    assert seen[0].url.params["range"] == "1d"
    assert seen[1].url.params["range"] == "2d" and seen[1].url.params["interval"] == "15m"
    assert q.quote_type == "CRYPTOCURRENCY" and q.change_pct is not None
    # the type is remembered: the next fetch goes straight to 2d, one request
    await src.fetch("BTC-USD")
    assert len(seen) == 3 and seen[2].url.params["range"] == "2d"
    await src._client.aclose()


async def test_equity_fetch_is_single_request():
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return json_response("chart_tel2.json")

    src, client = make_source(handler)
    async with client:
        await src.fetch("TEL2-B.ST")
        await src.fetch("TEL2-B.ST")
    assert len(seen) == 2 and all(r.url.params["range"] == "1d" for r in seen)


@pytest.mark.parametrize(
    "period,rng,interval", [("5d", "5d", "30m"), ("1mo", "1mo", "1d"), ("1y", "1y", "1d")]
)
async def test_series_ranges(period, rng, interval):
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return json_response("chart_tel2.json")

    src, client = make_source(handler)
    async with client:
        s = await src.series("TEL2-B.ST", period)
    assert s.period == period and s.points
    assert seen[0].url.params["range"] == rng and seen[0].url.params["interval"] == interval


async def test_series_unknown_period_is_source_error():
    src, client = make_source(lambda r: json_response("chart_tel2.json"))
    async with client:
        with pytest.raises(SourceError):
            await src.series("TEL2-B.ST", "10y")


async def test_search_ok_and_errors():
    seen: list[httpx.Request] = []

    def ok(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return json_response("search_telia.json")

    src, client = make_source(ok)
    async with client:
        hits = await src.search("telia")
    assert hits and seen[0].url.params["q"] == "telia" and seen[0].url.params["newsCount"] == "0"

    src, client = make_source(lambda r: httpx.Response(429))
    async with client:
        with pytest.raises(RateLimited):
            await src.search("telia")


def test_payload_copy_helper_is_independent():
    # guards the synthetic-state tests: load() must return a fresh object every call
    a, b = load("chart_tel2.json"), load("chart_tel2.json")
    assert a is not b and copy.deepcopy(a) == b
