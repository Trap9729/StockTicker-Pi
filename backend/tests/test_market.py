import pytest

from stockticker.quotes.market import market_state

PERIODS = {
    "pre": {"start": 0, "end": 100},
    "regular": {"start": 100, "end": 200},
    "post": {"start": 200, "end": 300},
}


@pytest.mark.parametrize("now,expected", [(50, "PRE"), (150, "REGULAR"), (250, "POST"), (400, "CLOSED")])
def test_market_state(now, expected):
    assert market_state("EQUITY", PERIODS, now) == expected


def test_crypto_always():
    assert market_state("CRYPTOCURRENCY", None, 0) == "ALWAYS"


def test_no_periods_is_closed():
    assert market_state("EQUITY", None, 150) == "CLOSED"


def test_partial_periods_do_not_crash():
    assert market_state("EQUITY", {"regular": {"start": 100, "end": 200}}, 150) == "REGULAR"
    assert market_state("EQUITY", {"regular": {"start": 100, "end": 200}}, 50) == "CLOSED"
