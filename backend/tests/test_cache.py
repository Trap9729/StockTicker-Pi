from __future__ import annotations

import json

from stockticker.cache import QuoteCache
from stockticker.quotes.fake import FakeSource
from stockticker.quotes.model import Series, SeriesPoint


async def _sample():
    return await FakeSource(clock=lambda: 1_766_000_000.0).fetch("TEL2-B.ST")


async def test_cache_flush_roundtrip(tmp_path):
    quote, day = await _sample()
    path = tmp_path / "cache" / "quotes.json"  # parent dir does not exist yet
    c = QuoteCache(path)
    c.put_quote(quote)
    c.put_series(day)
    assert c.dirty
    c.flush()
    assert not c.dirty and path.exists()

    c2 = QuoteCache(path)
    c2.load()
    assert c2.quotes == {quote.symbol: quote}
    assert c2.series == {(day.symbol, day.period): day}
    assert not c2.dirty


async def test_flush_only_when_dirty(tmp_path):
    path = tmp_path / "quotes.json"
    c = QuoteCache(path)
    c.flush()
    assert not path.exists()


def test_cache_missing_file_loads_empty(tmp_path):
    c = QuoteCache(tmp_path / "nope.json")
    c.load()
    assert c.quotes == {} and c.series == {}


def test_cache_corrupt_file_loads_empty(tmp_path):
    for junk in (b"", b"\x00\xff\xfe garbage", b"{not json", b"[1, 2]", b'"str"', b'{"quotes": 5, "series": 7}'):
        path = tmp_path / "quotes.json"
        path.write_bytes(junk)
        c = QuoteCache(path)
        c.load()
        assert c.quotes == {} and c.series == {}


async def test_cache_skips_bad_entries_keeps_good(tmp_path):
    quote, day = await _sample()
    path = tmp_path / "quotes.json"
    path.write_text(
        json.dumps(
            {
                "quotes": {
                    quote.symbol: quote.to_json(),
                    "MISSING": {"symbol": "MISSING"},  # missing keys -> TypeError
                    "EXTRA": {**quote.to_json(), "surprise": 1},  # extra key -> TypeError
                    "STR": "x",
                },
                "series": [day.to_json(), {"symbol": "X"}, "junk"],
            }
        ),
        "utf-8",
    )
    c = QuoteCache(path)
    c.load()
    assert list(c.quotes) == [quote.symbol]
    assert list(c.series) == [(day.symbol, day.period)]


def test_load_resets_previous_content(tmp_path):
    c = QuoteCache(tmp_path / "q.json")
    c.series[("A", "1y")] = Series("A", "1y", [SeriesPoint(1, 2.0)], 0.0)
    c.load()
    assert c.series == {}
