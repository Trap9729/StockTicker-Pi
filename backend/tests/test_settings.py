from __future__ import annotations

import pytest
from pydantic import ValidationError

from stockticker.settings import (
    PriceLimit,
    preserve_backend_state,
    Display,
    Element,
    NightWindow,
    Settings,
    Stock,
    default_template,
    elements_for,
    migrate,
)


def test_default_template_order_and_enabled():
    t = default_template()
    assert [e.type for e in t][:6] == ["name", "price", "change", "chart", "open", "prev_close"]
    assert [e.type for e in t if e.enabled] == ["name", "price", "change", "chart", "open", "prev_close"]
    assert len(t) == 13


def test_limits():
    with pytest.raises(ValidationError):
        Settings(stocks=[Stock(id=str(i), symbol="A", name="A") for i in range(17)])
    with pytest.raises(ValidationError):
        Display(rows_per_page=9)
    with pytest.raises(ValidationError):
        Settings(timezone="Mars/Olympus")
    with pytest.raises(ValidationError):
        NightWindow(start="24:00")


def test_duplicate_stock_ids_rejected():
    with pytest.raises(ValidationError):
        Settings(stocks=[Stock(id="a", symbol="A", name="A"), Stock(id="a", symbol="B", name="B")])


def test_elements_for_uses_template_when_none():
    s = Settings()
    assert elements_for(s, Stock(id="1", symbol="A", name="A")) is s.template
    own = [Element(type="volume")]
    assert elements_for(s, Stock(id="2", symbol="B", name="B", elements=own)) == own


def test_defaults_are_not_shared_between_instances():
    a, b = Settings(), Settings()
    a.template[0].options["show"] = "both"
    assert b.template[0].options["show"] == "name"
    a.stocks.append(Stock(id="1", symbol="A", name="A"))
    assert b.stocks == []


def test_extra_keys_ignored():
    assert Settings.model_validate({"bogus": 1}).schema_version == 1


def test_migrate_rejects_future_version():
    assert migrate({"schema_version": 1}) == {"schema_version": 1}
    with pytest.raises(ValueError):
        migrate({"schema_version": 99})


def _with_limits(*limits: PriceLimit, stock_id: str = "s1") -> Settings:
    return Settings(stocks=[Stock(id=stock_id, symbol="A", name="A", limits=list(limits))])


def test_preserve_backend_state_takes_armed_from_current_for_known_ids():
    current = _with_limits(PriceLimit(id="l1", direction="above", level=1, armed=False))
    incoming = _with_limits(
        PriceLimit(id="l1", direction="above", level=1, armed=True),
        PriceLimit(id="new", direction="below", level=2, armed=True),
    )
    out = preserve_backend_state(incoming, current)
    assert [lim.armed for lim in out.stocks[0].limits] == [False, True]
    assert incoming.stocks[0].limits[0].armed is True  # input untouched


def test_preserve_backend_state_ignores_same_limit_id_on_another_stock():
    current = _with_limits(PriceLimit(id="l1", direction="above", level=1, armed=False), stock_id="s1")
    incoming = _with_limits(PriceLimit(id="l1", direction="above", level=1, armed=True), stock_id="s2")
    assert preserve_backend_state(incoming, current).stocks[0].limits[0].armed is True
