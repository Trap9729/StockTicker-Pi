from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from stockticker.app import Deps, create_app
from stockticker.events import EventBus
from stockticker.proc import CmdResult
from stockticker.quotes.fake import FakeSource
from stockticker.updates import InstallError, UpdateManager, latest_release, parse_version


@pytest.mark.parametrize(
    "t,v",
    [("v1.2.3", (1, 2, 3)), ("1.10.0", (1, 10, 0)), ("v1.2", None), ("nightly", None), ("v1.2.3-rc1", None), ("", None)],
)
def test_parse_version(t, v):
    assert parse_version(t) == v


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _release_handler(tag: str, body: str = "Nytt"):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/repos/me/ticker/releases/latest"
        assert request.headers["accept"] == "application/vnd.github+json"
        return httpx.Response(200, json={"tag_name": tag, "body": body, "published_at": "2026-12-01T10:00:00Z"})

    return handler


def _config(config, repo="me/ticker", version="0.1.0"):
    from dataclasses import replace

    return replace(config, repo=repo, version=version)


def _manager(config, handler, run=None, **kw):
    calls: list[list[str]] = []

    def fake_run(args):
        calls.append(args)
        return CmdResult(0, "", "")

    return UpdateManager(config, _client(handler), run=run or fake_run, bus=EventBus(), **kw), calls


async def test_latest_release_parses(config):
    async with _client(_release_handler("v0.2.0", "Anteckningar")) as c:
        rel = await latest_release(c, "me/ticker")
    assert (rel.version, rel.notes, rel.published_at) == ("0.2.0", "Anteckningar", "2026-12-01T10:00:00Z")


async def test_latest_release_404_and_bad_tag_are_none():
    async with _client(lambda r: httpx.Response(404)) as c:
        assert await latest_release(c, "me/ticker") is None
    async with _client(_release_handler("nightly")) as c:
        assert await latest_release(c, "me/ticker") is None


async def test_check_available(config):
    m, _ = _manager(_config(config), _release_handler("v0.2.0", "Nytt"))
    assert await m.check() == {"current": "0.1.0", "latest": "0.2.0", "available": True, "notes": "Nytt"}


@pytest.mark.parametrize("tag", ["v0.1.0", "v0.0.9"])
async def test_check_same_or_older_not_available(config, tag):
    m, _ = _manager(_config(config), _release_handler(tag))
    assert (await m.check())["available"] is False


async def test_check_offline_returns_error_not_crash(config):
    def boom(request):
        raise httpx.ConnectError("down")

    m, _ = _manager(_config(config), boom)
    assert await m.check() == {"available": False, "error": "Ingen kontakt med GitHub"}


async def test_check_github_error_status(config):
    m, _ = _manager(_config(config), lambda r: httpx.Response(403))
    assert await m.check() == {"available": False, "error": "Ingen kontakt med GitHub"}


async def test_check_no_repo_makes_no_request(config):
    def boom(request):
        raise AssertionError("no http call expected")

    m, _ = _manager(_config(config, repo=""), boom)
    assert await m.check() == {"available": False, "error": "Inget repo inställt"}


async def test_check_non_semver_current(config):
    m, _ = _manager(_config(config, version="dev"), _release_handler("v0.2.0"))
    assert (await m.check())["available"] is False


async def test_request_install_writes_request_and_starts_unit(config):
    cfg = _config(config, version="0.1.0")
    cfg = type(cfg)(**{**cfg.__dict__, "fake_hw": False})
    m, calls = _manager(cfg, _release_handler("v0.2.0"))
    m.request_install("0.2.0")
    req = json.loads((cfg.update_dir / "request.json").read_text("utf-8"))
    assert set(req) == {"version", "request_id", "requested_at"}
    assert req["version"] == "0.2.0" and len(req["request_id"]) == 32 and req["requested_at"] > 0
    assert not (cfg.update_dir / "status.json").exists()  # the root updater owns status.json
    assert calls == [["systemctl", "start", "--no-block", "stockticker-updater.service"]]


async def test_request_install_failure_raises(config):
    cfg = type(config)(**{**config.__dict__, "fake_hw": False})
    m, _ = _manager(cfg, _release_handler("v0.2.0"), run=lambda a: CmdResult(1, "", "boom"))
    with pytest.raises(InstallError):
        m.request_install("0.2.0")


async def test_request_install_fake_hw_skips_systemctl(config):
    m, calls = _manager(config, _release_handler("v0.2.0"))  # conftest config has fake_hw=True
    m.request_install("0.2.0")
    assert calls == []
    assert (config.update_dir / "request.json").exists()
    assert not (config.update_dir / "status.json").exists()


async def test_request_install_oserror_becomes_install_error(config):
    cfg = type(config)(**{**config.__dict__, "fake_hw": False})
    m, _ = _manager(cfg, _release_handler("v0.2.0"))
    (cfg.update_dir / "request.json").mkdir()  # a directory in the way: the atomic rename fails
    with pytest.raises(InstallError):
        m.request_install("0.2.0")


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


def _request_id(config):
    return json.loads((config.update_dir / "request.json").read_text("utf-8"))["request_id"]


def _write_status(config, **data):
    (config.update_dir / "status.json").write_text(json.dumps(data), "utf-8")


def test_status_without_request_is_idle(config):
    m, _ = _manager(config, _release_handler("v0.2.0"))
    assert m.status() == {"state": "idle"}
    _write_status(config, state="downloading", request_id="foreign")  # nobody asked: ignore
    assert m.status() == {"state": "idle"}


def test_status_requested_then_matching_then_foreign(config):
    clock = Clock()
    m, _ = _manager(config, _release_handler("v0.2.0"), clock=clock)
    m.request_install("0.2.0")
    assert m.status() == {"state": "requested", "version": "0.2.0"}
    _write_status(config, state="done", version="0.1.9", request_id="old-request")  # last time's result
    assert m.status() == {"state": "requested", "version": "0.2.0"}
    _write_status(config, state="installing", request_id=_request_id(config))
    assert m.status()["state"] == "installing"
    (config.update_dir / "status.json").write_text("{torn", "utf-8")
    assert m.status()["state"] == "requested"


def test_status_survives_app_restart(config):
    m, _ = _manager(config, _release_handler("v0.2.0"))
    m.request_install("0.2.0")
    _write_status(config, state="switching", request_id=_request_id(config))
    m2, _ = _manager(config, _release_handler("v0.2.0"))  # a new process: nothing in memory
    assert m2.status()["state"] == "switching"


def test_status_times_out_after_60s_without_matching_status(config):
    clock = Clock()
    m, _ = _manager(config, _release_handler("v0.2.0"), clock=clock)
    m.request_install("0.2.0")
    clock.now += 59
    assert m.status()["state"] == "requested"
    clock.now += 2
    assert m.status() == {"state": "failed", "message": "Uppdateringen startade inte"}
    _write_status(config, state="downloading", request_id=_request_id(config))  # it did start after all
    assert m.status()["state"] == "downloading"


def test_is_busy_follows_status(config):
    clock = Clock()
    m, _ = _manager(config, _release_handler("v0.2.0"), clock=clock)
    assert m.is_busy() is False
    m.request_install("0.2.0")
    assert m.is_busy() is True
    _write_status(config, state="done", request_id=_request_id(config))
    assert m.is_busy() is False
    m.request_install("0.3.0")
    clock.now += 61  # never started: failed is terminal, a new try is allowed
    assert m.is_busy() is False


async def test_polling_publishes_until_terminal(config):
    states = iter(["installing", "done"])
    bus = EventBus()
    q = bus.subscribe()

    async def fake_sleep(_):
        _write_status(config, state=next(states), request_id=_request_id(config))

    m = UpdateManager(config, _client(_release_handler("v0.2.0")), run=lambda a: CmdResult(0, "", ""), bus=bus, sleep=fake_sleep)
    m.request_install("0.2.0")
    m.start_polling()
    await asyncio.wait_for(m._poll_task, 2)
    got = [q.get_nowait() for _ in range(q.qsize())]
    assert [e["state"] for e in got] == ["requested", "installing", "done"]
    assert all(e["type"] == "update" for e in got)


async def test_start_polling_noop_when_terminal(config):
    m, _ = _manager(config, _release_handler("v0.2.0"))
    m.start_polling()
    assert m._poll_task is None


# --- routes ---------------------------------------------------------------------------------


@pytest.fixture
def make_api(config):
    async def factory(handler, cfg=None, run=None):
        cfg = cfg or _config(config)
        calls: list[list[str]] = []

        def fake_run(args):
            calls.append(args)
            return CmdResult(0, "", "")

        app = create_app(cfg, deps=Deps(source=FakeSource(seed=1), update_client=_client(handler), run=run or fake_run))
        c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1")
        return c, calls

    return factory


async def test_route_check_and_install(make_api, config):
    cfg = type(config)(**{**_config(config).__dict__, "fake_hw": False})
    c, calls = await make_api(_release_handler("v0.2.0"), cfg)
    async with c:
        assert (await c.get("/api/update/check")).json()["available"] is True
        r = await c.post("/api/update/install", json={"version": "0.2.0"})
        assert r.status_code == 202
        assert calls[-1][:3] == ["systemctl", "start", "--no-block"]
        assert (await c.get("/api/update/status")).json() == {"state": "requested", "version": "0.2.0"}
        await c._transport.app.state.updates.stop()  # the 2 s poll would outlive the test


async def test_install_refused_when_not_available(make_api):
    c, calls = await make_api(_release_handler("v0.1.0"))
    async with c:
        r = await c.post("/api/update/install", json={"version": "0.1.0"})
        assert r.status_code == 409
        r = await c.post("/api/update/install", json={"version": "9.9.9"})  # not what GitHub offers
        assert r.status_code == 409
    assert calls == []


async def test_install_failure_is_500_with_message(make_api, config):
    cfg = type(config)(**{**_config(config).__dict__, "fake_hw": False})
    c, _ = await make_api(_release_handler("v0.2.0"), cfg, run=lambda a: CmdResult(1, "", "x"))
    async with c:
        r = await c.post("/api/update/install", json={"version": "0.2.0"})
        assert r.status_code == 500
        assert r.json() == {"error": "Kunde inte starta uppdateringen"}


async def test_health_ui_only_for_own_version(make_api, config):
    c, _ = await make_api(_release_handler("v0.2.0"))
    async with c:
        r = await c.post("/api/health/ui", json={"version": "9.9.9"})
        assert r.status_code == 204
        assert not (config.run_dir / "healthy").exists()
        r = await c.post("/api/health/ui", json={"version": config.version})
        assert r.status_code == 204
    assert (config.run_dir / "healthy").read_text("utf-8") == config.version


async def test_install_refused_while_one_is_running(make_api, config):
    cfg = type(config)(**{**_config(config).__dict__, "fake_hw": False})
    c, calls = await make_api(_release_handler("v0.2.0"), cfg)
    async with c:
        assert (await c.post("/api/update/install", json={"version": "0.2.0"})).status_code == 202
        first = (config.update_dir / "request.json").read_text("utf-8")
        r = await c.post("/api/update/install", json={"version": "0.2.0"})
        assert r.status_code == 409
        assert r.json() == {"error": "Uppdatering pågår"}
        assert (config.update_dir / "request.json").read_text("utf-8") == first
        assert len(calls) == 1
        await c._transport.app.state.updates.stop()


async def test_route_install_runs_blocking_call_off_the_loop(make_api, config):
    import threading

    cfg = type(config)(**{**_config(config).__dict__, "fake_hw": False})
    seen = []
    loop_thread = threading.get_ident()

    def run(args):
        seen.append(threading.get_ident())
        return CmdResult(0, "", "")

    c, _ = await make_api(_release_handler("v0.2.0"), cfg, run=run)
    async with c:
        assert (await c.post("/api/update/install", json={"version": "0.2.0"})).status_code == 202
        await c._transport.app.state.updates.stop()
    assert seen and seen[0] != loop_thread


async def test_route_install_oserror_is_500_message(make_api, config):
    cfg = type(config)(**{**_config(config).__dict__, "fake_hw": False})
    (cfg.update_dir / "request.json").mkdir()
    c, _ = await make_api(_release_handler("v0.2.0"), cfg)
    async with c:
        r = await c.post("/api/update/install", json={"version": "0.2.0"})
        assert (r.status_code, r.json()) == (500, {"error": "Kunde inte starta uppdateringen"})


async def test_healthy_file_written_atomically(make_api, config):
    c, _ = await make_api(_release_handler("v0.2.0"))
    async with c:
        await c.post("/api/health/ui", json={"version": config.version})
    assert sorted(p.name for p in config.run_dir.iterdir()) == ["healthy"]  # no temp file left behind


async def test_concurrent_installs_serialised(config):
    cfg = type(config)(**{**_config(config).__dict__, "fake_hw": False})
    calls: list[list[str]] = []
    writes = []

    async def slow_handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.1)  # the GitHub round trip where the old guard let a second POST through
        return _release_handler("v0.2.0")(request)

    app = create_app(
        cfg,
        deps=Deps(source=FakeSource(seed=1), update_client=_client(slow_handler), run=lambda a: calls.append(a) or CmdResult(0, "", "")),
    )
    orig = app.state.updates.request_install

    def counting(version):
        writes.append(version)
        orig(version)

    app.state.updates.request_install = counting
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as c:
        rs = await asyncio.gather(*(c.post("/api/update/install", json={"version": "0.2.0"}) for _ in range(2)))
        await app.state.updates.stop()
    assert sorted(r.status_code for r in rs) == [202, 409]
    assert writes == ["0.2.0"] and len(calls) == 1


def test_request_json_stays_for_the_whole_sequence(config):
    """Contract: the updater never deletes request.json; the next request replaces it."""
    m, _ = _manager(config, _release_handler("v0.2.0"))
    m.request_install("0.2.0")
    req = config.update_dir / "request.json"
    assert req.exists() and m.status()["state"] == "requested" and m.is_busy()
    _write_status(config, state="installing", request_id=_request_id(config))
    assert req.exists() and m.status()["state"] == "installing" and m.is_busy()
    _write_status(config, state="done", version="0.2.0", request_id=_request_id(config))
    assert req.exists() and m.status()["state"] == "done" and not m.is_busy()
