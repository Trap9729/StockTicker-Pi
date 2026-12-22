"""The app has no login: what stands between it and a web page in the captive-portal window
is the Host allowlist, the Origin check and the framing headers."""

from __future__ import annotations

import asyncio
import dataclasses

import httpx
import pytest

from stockticker.app import Deps, create_app
from stockticker.config import load_config
from stockticker.quotes.fake import FakeSource
from stockticker.wifi import FakeWifi


@pytest.fixture
def wifi() -> FakeWifi:
    return FakeWifi()


@pytest.fixture
def app(config, wifi):
    return create_app(config, deps=Deps(source=FakeSource(seed=1), wifi=wifi))


@pytest.fixture
async def api(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as c:
        yield c


def _assert_unframeable(r: httpx.Response) -> None:
    assert r.headers["content-security-policy"] == "frame-ancestors 'none'"
    assert r.headers["x-frame-options"] == "DENY"


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.1:8000", "localhost", "LocalHost:80"])
async def test_allowed_hosts_any_port(api, host):
    r = await api.get("/api/health", headers={"Host": host})
    assert r.status_code == 200
    _assert_unframeable(r)


@pytest.mark.parametrize(
    "host",
    ["evil.example", "evil.example:80", "127.0.0.1.evil.example", "evil.example@127.0.0.1", "192.168.1.5", ""],
)
async def test_foreign_host_is_refused(api, host):
    for path in ("/api/state", "/"):  # DNS rebinding: nothing may be readable
        r = await api.get(path, headers={"Host": host})
        assert r.status_code == 400 and r.json() == {"code": "bad_host"}
        _assert_unframeable(r)


@pytest.mark.parametrize("path", ["/api/system/calibrate", "/api/wifi/portal/open"])
@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "http://evil.example"},
        {"Origin": "null"},
        {"Origin": "https://127.0.0.1"},
        {"Origin": "http://127.0.0.1.evil.example"},
        {"Sec-Fetch-Site": "cross-site"},
    ],
)
async def test_cross_site_change_is_forbidden(api, app, path, headers):
    r = await api.post(path, headers=headers)
    assert r.status_code == 403 and r.json() == {"code": "forbidden"}
    _assert_unframeable(r)
    assert not app.state.calibrator.running and not app.state.portal.is_open


@pytest.mark.parametrize("method", ["PUT", "DELETE", "PATCH"])
async def test_every_changing_method_is_checked(api, method):
    r = await api.request(method, "/api/wifi/country", headers={"Origin": "http://evil.example"})
    assert r.status_code == 403


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": "http://127.0.0.1", "Sec-Fetch-Site": "same-origin"},
        {"Origin": "http://127.0.0.1:8000"},
        {"Origin": "http://localhost"},
    ],
)
async def test_own_page_may_change_things(api, app, headers):
    r = await api.post("/api/wifi/portal/open", headers=headers)
    assert r.status_code == 204 and app.state.portal.is_open
    _assert_unframeable(r)
    await api.post("/api/wifi/portal/close", headers=headers)


async def test_reading_with_a_foreign_origin_is_left_to_the_browser(api):
    assert (await api.get("/api/health", headers={"Origin": "http://evil.example"})).status_code == 200


async def test_static_files_are_unframeable(api):
    r = await api.get("/")
    assert r.status_code == 200
    _assert_unframeable(r)


async def test_text_plain_json_is_not_accepted(api, wifi):
    """A cross-site page can send text/plain without a preflight: it must not be parsed."""
    before = wifi.saved()
    r = await api.post(
        "/api/wifi/connect", content=b'{"ssid": "Evil"}', headers={"Content-Type": "text/plain"}
    )
    assert r.status_code == 400 and r.json() == {"code": "invalid"}
    assert wifi.saved() == before


async def test_events_still_stream_through_the_middleware(app):
    sent: asyncio.Queue[dict] = asyncio.Queue()

    async def receive() -> dict:
        await asyncio.Event().wait()  # the client stays connected
        raise AssertionError

    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"}, "http_version": "1.1",
        "method": "GET", "scheme": "http", "path": "/api/events", "raw_path": b"/api/events",
        "query_string": b"", "root_path": "", "headers": [(b"host", b"127.0.0.1")],
        "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 80),
    }  # fmt: skip
    task = asyncio.create_task(app(scope, receive, sent.put))
    try:
        start = await asyncio.wait_for(sent.get(), 5)
        headers = dict(start["headers"])
        assert start["status"] == 200 and headers[b"x-frame-options"] == b"DENY"
        assert headers[b"content-type"].startswith(b"text/event-stream")
        first = await asyncio.wait_for(sent.get(), 5)  # arrives while the stream is still open
        assert first["body"].startswith(b'data: {"type":"hello"') and first["more_body"]
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_allowed_hosts_come_from_config(config):
    assert load_config({}).allowed_hosts == ("127.0.0.1", "localhost")
    assert load_config({"STOCKTICKER_ALLOWED_HOSTS": "Ticker.local, 127.0.0.1"}).allowed_hosts == (
        "ticker.local",
        "127.0.0.1",
    )
    app = create_app(dataclasses.replace(config, allowed_hosts=("ticker.local",)))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://ticker.local") as c:
        assert (await c.post("/api/display/wake", headers={"Origin": "http://ticker.local"})).status_code == 204
        assert (await c.get("/api/health", headers={"Host": "127.0.0.1"})).status_code == 400
