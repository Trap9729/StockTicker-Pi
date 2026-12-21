from __future__ import annotations

from pathlib import Path

from stockticker.alerts import AlertEngine
from stockticker.events import EventBus
from stockticker.quotes.model import Quote
from stockticker.settings import PriceLimit, Settings, Stock
from stockticker.settings_store import SettingsStore


def quote(price: float | None, symbol: str = "AAPL") -> Quote:
    return Quote(
        symbol=symbol, name="Apple", currency="USD", quote_type="EQUITY", price=price,
        change_abs=None, change_pct=None, open=None, prev_close=None, day_high=None,
        day_low=None, volume=None, high_52w=None, low_52w=None, market_state="REGULAR",
        exchange=None, exchange_tz=None, delay_min=None, ext_price=None,
        ext_change_pct=None, fetched_at=0.0,
    )


def make(tmp_path: Path, limits: list[PriceLimit], night: bool = False):
    store = SettingsStore(tmp_path / "settings.json")
    store.save(Settings(stocks=[Stock(id="s1", symbol="AAPL", name="Apple", limits=limits)]))
    bus = EventBus()
    q = bus.subscribe()
    state = {"night": night}
    engine = AlertEngine(store, bus, lambda: state["night"], clock=lambda: 1000.0)
    return store, engine, q, state


def drain(q) -> list[dict]:
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out


def lim(id: str = "a", level: float = 140.0, **k) -> PriceLimit:
    return PriceLimit(id=id, direction=k.get("d", "above"), level=level, repeat=k.get("r", False))


async def test_stale_quote_ignored(tmp_path):
    store, engine, q, _ = make(tmp_path, [lim()])
    engine.on_quote(store.current.stocks[0], quote(150.0), fresh=False)
    assert drain(q) == [] and engine.active == [] and engine.night_queue == []
    assert store.current.stocks[0].limits[0].armed is True


async def test_none_price_ignored(tmp_path):
    store, engine, q, _ = make(tmp_path, [lim()])
    engine.on_quote(store.current.stocks[0], quote(None), fresh=True)
    assert drain(q) == [] and engine.active == []


async def test_day_fire_publishes_alert_and_is_active(tmp_path):
    store, engine, q, _ = make(tmp_path, [lim()])
    engine.on_quote(store.current.stocks[0], quote(141.0), fresh=True)
    events = drain(q)
    assert [e["type"] for e in events] == ["settings", "alert"]
    assert events[0]["settings"]["stocks"][0]["limits"][0]["armed"] is False
    assert events[0]["settings"] == store.current.model_dump(mode="json")
    a = events[1]["alert"]
    assert a["symbol"] == "AAPL" and a["name"] == "Apple" and a["direction"] == "above"
    assert a["level"] == 140.0 and a["price"] == 141.0 and a["at"] == 1000.0
    assert a["stock_id"] == "s1" and a["id"]
    assert [x.id for x in engine.active] == [a["id"]]


async def test_ack_removes_and_publishes_active(tmp_path):
    store, engine, q, _ = make(tmp_path, [lim()])
    engine.on_quote(store.current.stocks[0], quote(141.0), fresh=True)
    drain(q)
    aid = engine.active[0].id
    engine.ack("nope")  # unknown id: no-op
    assert len(engine.active) == 1
    engine.ack(aid)
    assert engine.active == []
    events = drain(q)
    assert events[-1] == {"type": "alerts", "active": []}


async def test_night_queues_then_summarises(tmp_path):
    store, engine, q, state = make(tmp_path, [lim("a", 140.0), lim("b", 145.0)], night=True)
    engine.on_quote(store.current.stocks[0], quote(150.0), fresh=True)
    assert all(e["type"] != "alert" for e in drain(q))
    assert len(engine.night_queue) == 2 and engine.active == []
    state["night"] = False
    engine.release_night_queue()
    events = drain(q)
    assert [e["type"] for e in events] == ["alert_summary"]
    assert len(events[0]["alerts"]) == 2
    assert engine.night_queue == [] and len(engine.active) == 2


async def test_release_empty_publishes_nothing(tmp_path):
    _, engine, q, _ = make(tmp_path, [lim()])
    engine.release_night_queue()
    assert drain(q) == []


async def test_fire_persists_disarm(tmp_path):
    store, engine, _, _ = make(tmp_path, [lim()])
    engine.on_quote(store.current.stocks[0], quote(141.0), fresh=True)
    reloaded = SettingsStore(tmp_path / "settings.json")
    reloaded.load()
    assert reloaded.current.stocks[0].limits[0].armed is False


async def test_no_save_when_nothing_changed(tmp_path):
    store, engine, _, _ = make(tmp_path, [lim()])
    before = store.current
    engine.on_quote(store.current.stocks[0], quote(100.0), fresh=True)
    assert store.current is before


async def test_uses_latest_settings_not_poller_snapshot(tmp_path):
    store, engine, q, _ = make(tmp_path, [lim("a", 140.0)])
    snapshot = store.current.stocks[0]
    # User raises the limit to 200 after the poller took its snapshot.
    store.save(store.current.model_copy(update={"stocks": [
        snapshot.model_copy(update={"limits": [lim("a", 200.0)]})]}))
    engine.on_quote(snapshot, quote(150.0), fresh=True)
    assert drain(q) == []
    assert store.current.stocks[0].limits[0].level == 200.0


async def test_removed_stock_ignored(tmp_path):
    store, engine, q, _ = make(tmp_path, [lim()])
    snapshot = store.current.stocks[0]
    store.save(Settings())
    engine.on_quote(snapshot, quote(150.0), fresh=True)
    assert drain(q) == [] and store.current.stocks == []


async def test_unchanged_limits_publish_no_settings_event(tmp_path):
    store, engine, q, _ = make(tmp_path, [lim()])
    engine.on_quote(store.current.stocks[0], quote(100.0), fresh=True)  # below the level: nothing happens
    assert drain(q) == []
