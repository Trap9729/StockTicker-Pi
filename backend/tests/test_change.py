import pytest

from stockticker.quotes.change import compute_change
from stockticker.quotes.model import SeriesPoint


def test_stock_change_vs_prev_close():
    a, p = compute_change("EQUITY", 132.40, 130.05, [], now=0)
    assert a == pytest.approx(2.35) and p == pytest.approx(1.80700, abs=1e-4)


def test_crypto_uses_24h_ago_not_prev_close():
    now = 1_000_000
    pts = [SeriesPoint(now - 86400 + 300, 100.0), SeriesPoint(now - 3600, 120.0)]
    assert compute_change("CRYPTOCURRENCY", 99.0, 50.0, pts, now) == (
        pytest.approx(-1.0),
        pytest.approx(-1.0),
    )


def test_crypto_without_24h_point_gives_none():
    assert compute_change("CRYPTOCURRENCY", 99.0, 50.0, [SeriesPoint(10, 1.0)], 1_000_000) == (None, None)


def test_crypto_without_any_points_gives_none():
    assert compute_change("CRYPTOCURRENCY", 99.0, 50.0, [], 1_000_000) == (None, None)


def test_missing_values_give_none():
    assert compute_change("EQUITY", None, 1.0, [], 0) == (None, None)
    assert compute_change("EQUITY", 1.0, None, [], 0) == (None, None)
    assert compute_change("EQUITY", 1.0, 0.0, [], 0) == (None, None)


def test_crypto_zero_reference_gives_none():
    now = 1_000_000
    assert compute_change("CRYPTOCURRENCY", 5.0, None, [SeriesPoint(now - 86400, 0.0)], now) == (None, None)
