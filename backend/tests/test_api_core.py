from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from stockticker.app import Deps, create_app, sse_stream
from stockticker.events import EventBus
from stockticker.quotes.fake import FakeSource
from stockticker.quotes.model import SourceError
from stockticker.settings import Settings


def _settings_body(**over) -> dict:
    body = Settings().model_dump(mode="json")
    body["stocks"] = [{"id": "s1", "symbol": "TEL2-B.ST", "name": "Tele2 AB ser. B"}]
    body.update(over)
    return body


@pytest.fixture
def app(config):
    return create_app(config, deps=Deps(source=FakeSource(seed=1)))


@pytest.fixture
async def api(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as c:
        yield c


async def test_state_shape(api, app):
    r = await api.get("/api/state")
    assert r.status_code == 200
    s = r.json()
    assert set(s) == {
        "version", "settings", "settings_source", "quotes", "series",
        "source", "alerts", "night", "time_synced",
    }
    assert s["version"] == app.state.config.version
    assert s["settings_source"] == "file"  # first boot: no file yet is not an error
    assert s["settings"]["display"]["rows_per_page"] == 5
    assert s["quotes"] == {} and s["series"] == [] and s["alerts"] == []
    assert s["night"] == "day" and s["time_synced"] is True
    assert set(s["source"]) == {"ok", "error", "last_ok", "interval_s", "symbol_errors"}


async def test_state_contains_quotes_after_a_poll(api, app):
    assert (await api.put("/api/settings", json=_settings_body())).status_code == 200
    await app.state.poller.tick()
    s = (await api.get("/api/state")).json()
    assert "TEL2-B.ST" in s["quotes"]
    assert s["series"] and s["series"][0]["symbol"] == "TEL2-B.ST"
    assert s["source"]["ok"] is True


async def test_put_settings_validates(api):
    body = _settings_body()
    body["display"]["rows_per_page"] = 9
    r = await api.put("/api/settings", json=body)
    assert r.status_code == 422


async def test_put_settings_persists_and_publishes(api, app, config):
    q = app.state.bus.subscribe()
    r = await api.put("/api/settings", json=_settings_body())
    assert r.status_code == 200
    assert r.json()["stocks"][0]["symbol"] == "TEL2-B.ST"
    saved = json.loads(config.settings_path.read_text("utf-8"))
    assert saved["stocks"][0]["id"] == "s1"
    ev = q.get_nowait()
    assert ev["type"] == "settings" and ev["settings"]["stocks"][0]["id"] == "s1"
    assert app.state.store.current.stocks[0].symbol == "TEL2-B.ST"


async def test_put_settings_refreshes_only_when_symbols_change(api, app, monkeypatch):
    calls = []

    async def fake_refresh():
        calls.append(1)

    monkeypatch.setattr(app.state.poller, "refresh_now", fake_refresh)

    async def settle():
        await asyncio.sleep(0)
        await asyncio.sleep(0)

    await api.put("/api/settings", json=_settings_body())
    await settle()
    assert len(calls) == 1
    await api.put("/api/settings", json=_settings_body(timezone="Europe/London"))
    await settle()
    assert len(calls) == 1  # same symbols: no extra round
    body = _settings_body()
    body["stocks"].append({"id": "s2", "symbol": "AAPL", "name": "Apple Inc."})
    await api.put("/api/settings", json=body)
    await settle()
    assert len(calls) == 2


async def test_search_short_query_empty(api):
    assert (await api.get("/api/search", params={"q": "t"})).json() == []
    assert (await api.get("/api/search")).json() == []


async def test_search_returns_hits(api):
    r = await api.get("/api/search", params={"q": "tele"})
    assert r.status_code == 200
    hits = r.json()
    assert hits and {"symbol", "name", "exchange", "quote_type"} <= set(hits[0])


async def test_search_error_502(config):
    source = FakeSource(seed=1)
    source.fail_next = SourceError("boom")
    app = create_app(config, deps=Deps(source=source))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as c:
        r = await c.get("/api/search", params={"q": "tele"})
    assert r.status_code == 502
    assert r.json() == {"error": "Ingen kontakt med Yahoo"}


async def test_series_validates_period_and_caches(api, app):
    assert (await api.get("/api/series/AAPL", params={"period": "3d"})).status_code == 422
    r = await api.get("/api/series/AAPL", params={"period": "5d"})
    assert r.status_code == 200
    assert r.json()["period"] == "5d" and r.json()["points"]
    assert ("AAPL", "5d") in app.state.cache.series


async def test_series_error_502(config):
    source = FakeSource(seed=1)
    source.fail_next = SourceError("boom")
    app = create_app(config, deps=Deps(source=source))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as c:
        r = await c.get("/api/series/AAPL", params={"period": "1y"})
    assert r.status_code == 502


async def test_sse_hello_first():
    bus = EventBus()
    gen = sse_stream(bus, "9.9.9", keepalive=0.05)
    first = await anext(gen)
    assert first.startswith("data: ")
    assert json.loads(first[6:]) == {"type": "hello", "version": "9.9.9"}
    bus.publish({"type": "x"})
    assert json.loads((await anext(gen))[6:]) == {"type": "x"}
    assert (await anext(gen)).startswith(": keepalive")  # idle: keepalive comment
    await gen.aclose()
    assert bus._subscribers == []


async def test_ack_removes_alert(api, app):
    from stockticker.tools import AlertEvent

    ev = AlertEvent("a1", "s1", "TEL2-B.ST", "Tele2", "above", 140.0, 141.0, 1.0)
    app.state.alerts.active.append(ev)
    assert [a["id"] for a in (await api.get("/api/state")).json()["alerts"]] == ["a1"]
    assert (await api.post("/api/alerts/a1/ack")).status_code == 204
    assert (await api.get("/api/state")).json()["alerts"] == []
    assert (await api.post("/api/alerts/nope/ack")).status_code == 204


async def test_night_and_time_hooks(config):
    async def synced() -> bool:
        return False

    app = create_app(config, deps=Deps(night_state=lambda: "dim", time_synced=synced))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as c:
        s = (await c.get("/api/state")).json()
    assert s["night"] == "dim" and s["time_synced"] is False
    assert app.state.alerts.is_night() is True


async def test_corrupt_settings_reports_defaults(config):
    config.settings_path.write_bytes(b"{ garbage")
    app = create_app(config, deps=Deps(source=FakeSource(seed=1)))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as c:
        assert (await c.get("/api/state")).json()["settings_source"] == "defaults"


async def test_put_settings_resets_settings_source_to_file(config):
    config.settings_path.write_bytes(b"{ garbage")
    app = create_app(config, deps=Deps(source=FakeSource(seed=1)))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as c:
        assert (await c.get("/api/state")).json()["settings_source"] == "defaults"
        assert (await c.put("/api/settings", json=_settings_body())).status_code == 200
        assert (await c.get("/api/state")).json()["settings_source"] == "file"


async def test_lifespan_runs_poller_and_flushes_on_exit(config, monkeypatch):
    app = create_app(config, deps=Deps(source=FakeSource(seed=1)))
    flushes = []
    real_flush = app.state.cache.flush
    monkeypatch.setattr(app.state.cache, "flush", lambda: (flushes.append(1), real_flush())[1])
    async with app.router.lifespan_context(app):
        for _ in range(5):
            await asyncio.sleep(0)
        task = app.state.poller_task
        assert not task.done()
        assert app.state.poller._running is True
        flushes.clear()
    assert task.done()  # cancelled on shutdown
    assert app.state.poller._running is False
    assert flushes  # cache flushed on the way out


async def test_put_settings_keeps_backend_owned_armed(api, app):
    body = _settings_body()
    body["stocks"][0]["limits"] = [{"id": "l1", "direction": "above", "level": 140.0}]
    assert (await api.put("/api/settings", json=body)).status_code == 200
    store = app.state.store
    stock = store.current.stocks[0]
    fired = stock.limits[0].model_copy(update={"armed": False})
    store.save(store.current.model_copy(update={"stocks": [stock.model_copy(update={"limits": [fired]})]}))
    body["stocks"][0]["limits"][0]["armed"] = True  # stale copy from a settings screen
    body["stocks"][0]["limits"].append({"id": "l2", "direction": "below", "level": 1.0, "armed": True})
    r = await api.put("/api/settings", json=body)
    assert r.status_code == 200
    assert [lim["armed"] for lim in r.json()["stocks"][0]["limits"]] == [False, True]
    assert [lim.armed for lim in store.current.stocks[0].limits] == [False, True]
