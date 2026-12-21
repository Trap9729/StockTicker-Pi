import dataclasses

import pytest

from stockticker.quotes.change import compute_change
from stockticker.quotes.fake import FakeSource
from stockticker.quotes.model import (
    Quote,
    RateLimited,
    SearchHit,
    Series,
    SeriesPoint,
    SourceError,
    UnknownSymbol,
)

NOW = 1_800_000_000.0


def make() -> FakeSource:
    return FakeSource(seed=1, clock=lambda: NOW)


def test_quote_json_roundtrip():
    q = Quote(
        symbol="X", name="X Corp", currency="SEK", quote_type="EQUITY", price=1.5,
        change_abs=0.5, change_pct=50.0, open=1.0, prev_close=1.0, day_high=2.0,
        day_low=0.5, volume=123, high_52w=3.0, low_52w=0.1, market_state="REGULAR",
        exchange="STO", exchange_tz="Europe/Stockholm", delay_min=15, ext_price=1.6,
        ext_change_pct=6.7, fetched_at=NOW,
    )
    assert Quote.from_json(q.to_json()) == q
    sparse = dataclasses.replace(
        q, currency=None, price=None, change_abs=None, change_pct=None, open=None,
        prev_close=None, day_high=None, day_low=None, volume=None, high_52w=None,
        low_52w=None, exchange=None, exchange_tz=None, delay_min=None, ext_price=None,
        ext_change_pct=None,
    )
    assert Quote.from_json(sparse.to_json()) == sparse


def test_series_json_roundtrip():
    s = Series("X", "1d", [SeriesPoint(1, 1.5), SeriesPoint(2, 2.5)], NOW)
    assert s.to_json()["points"] == [{"t": 1, "price": 1.5}, {"t": 2, "price": 2.5}]
    assert Series.from_json(s.to_json()) == s
    empty = Series("X", "5d", [], NOW)
    assert Series.from_json(empty.to_json()) == empty


def test_error_hierarchy():
    assert issubclass(RateLimited, SourceError) and issubclass(UnknownSymbol, SourceError)


async def test_fake_source_unknown():
    with pytest.raises(UnknownSymbol):
        await FakeSource().fetch("NOPE")
    with pytest.raises(UnknownSymbol):
        await FakeSource().series("NOPE", "1d")


@pytest.mark.parametrize("sym", ["TEL2-B.ST", "TELIA.ST", "VOLV-B.ST", "ERIC-B.ST", "BTC-USD", "AAPL"])
async def test_fetch_known_symbols(sym):
    q, s = await make().fetch(sym)
    assert q.symbol == sym and q.name and q.price is not None
    assert s.symbol == sym and s.period == "1d" and len(s.points) > 2
    assert q.fetched_at == NOW
    a, p = compute_change(q.quote_type, q.price, q.prev_close, s.points, NOW)
    assert a is not None and p is not None
    assert (q.change_abs, q.change_pct) == (a, p)


async def test_types_and_states():
    f = make()
    btc, _ = await f.fetch("BTC-USD")
    assert (btc.quote_type, btc.currency, btc.market_state) == ("CRYPTOCURRENCY", "USD", "ALWAYS")
    tel, _ = await f.fetch("TEL2-B.ST")
    assert (tel.quote_type, tel.currency) == ("EQUITY", "SEK")
    aapl, _ = await f.fetch("AAPL")
    assert (aapl.quote_type, aapl.currency) == ("EQUITY", "USD")


async def test_deterministic_for_same_seed_and_clock():
    assert await make().fetch("AAPL") == await make().fetch("AAPL")


async def test_series_periods():
    s = await make().series("AAPL", "5d")
    assert s.period == "5d" and s.points


async def test_search_case_insensitive_symbol_and_name():
    f = make()
    syms = {h.symbol for h in await f.search("tel")}
    assert {"TEL2-B.ST", "TELIA.ST"} <= syms
    assert all(isinstance(h, SearchHit) for h in await f.search("TEL"))
    assert "BTC-USD" in {h.symbol for h in await f.search("bitcoin")}
    assert await f.search("zzzz") == []


async def test_fail_next_raises_once_per_method():
    f = make()
    for call in (lambda: f.fetch("AAPL"), lambda: f.series("AAPL", "1d"), lambda: f.search("a")):
        f.fail_next = RateLimited("slow down")
        with pytest.raises(RateLimited):
            await call()
        assert f.fail_next is None
        await call()
