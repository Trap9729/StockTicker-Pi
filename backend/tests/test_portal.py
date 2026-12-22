from __future__ import annotations

import subprocess
from pathlib import Path

import httpx
import pytest

from stockticker.app import Deps, create_app
from stockticker.config import load_config
from stockticker.portal import PortalError, PortalWindow, spawn
from stockticker.quotes.fake import FakeSource

FLAGS = [
    "--user-data-dir=/tmp/stockticker-portal",
    "--class=stockticker-portal",
    "--no-first-run",
    "--ozone-platform=wayland",
]


class Proc:
    def __init__(self, args: list[str], stubborn: bool = False) -> None:
        self.args = args
        self.stubborn = stubborn
        self.log: list[str] = []
        self.returncode: int | None = None

    def poll(self):
        return self.returncode

    def terminate(self) -> None:
        self.log.append("terminate")
        if not self.stubborn:
            self.returncode = -15

    def kill(self) -> None:
        self.log.append("kill")
        self.returncode = -9

    def wait(self, timeout: float | None = None) -> int:
        self.log.append(f"wait {timeout}")
        if self.returncode is None:
            raise subprocess.TimeoutExpired(self.args, timeout)
        return self.returncode


class Spawner:
    def __init__(self, stubborn: bool = False, missing: str = "") -> None:
        self.procs: list[Proc] = []
        self.stubborn = stubborn
        self.missing = missing

    def __call__(self, args: list[str]) -> Proc:
        if args[0] == self.missing:
            raise FileNotFoundError(args[0])
        self.procs.append(Proc(args, self.stubborn))
        return self.procs[-1]


def window(spawner: Spawner, **kwargs) -> PortalWindow:
    kwargs.setdefault("which", lambda name: f"/usr/bin/{name}")
    return PortalWindow(spawner, **kwargs)


def test_portal_open_close():
    spawner = Spawner()
    w = window(spawner)
    assert not w.is_open
    w.open()
    browser, keyboard = spawner.procs
    assert browser.args == ["/usr/bin/chromium-browser", "--app=http://neverssl.com", *FLAGS]
    assert keyboard.args == ["wvkbd-mobintl"]
    assert w.is_open
    w.close()
    assert not w.is_open
    for p in (browser, keyboard):
        assert p.log[0] == "terminate" and "kill" not in p.log and any(x.startswith("wait") for x in p.log)
    w.close()  # nothing open: nothing happens
    assert browser.log.count("terminate") == 1


def test_close_kills_and_reaps_after_three_seconds():
    spawner = Spawner(stubborn=True)
    w = window(spawner)
    w.open()
    w.close()
    for p in spawner.procs:
        assert p.log[0] == "terminate" and "kill" in p.log
        assert p.log[-1].startswith("wait")  # reaped after the kill
        assert float(p.log[1].split()[1]) <= 3.0


def test_open_again_closes_the_old_one_first():
    spawner = Spawner()
    w = window(spawner)
    w.open()
    w.open("https://example.com/login")
    assert len(spawner.procs) == 4
    assert all("terminate" in p.log for p in spawner.procs[:2])
    assert spawner.procs[2].args[1] == "--app=https://example.com/login"


def test_falls_back_to_chromium_and_honours_config():
    spawner = Spawner()
    window(spawner, which=lambda n: "/usr/bin/chromium" if n == "chromium" else None, keyboard=False).open()
    assert [p.args[0] for p in spawner.procs] == ["/usr/bin/chromium"]
    spawner = Spawner()
    window(spawner, browser="firefox", args=("--x",), keyboard_cmd=("squeekboard", "-v")).open()
    assert spawner.procs[0].args == ["firefox", "--app=http://neverssl.com", "--x"]
    assert spawner.procs[1].args == ["squeekboard", "-v"]


def test_no_browser_raises():
    spawner = Spawner()
    w = window(spawner, which=lambda n: None)
    with pytest.raises(PortalError):
        w.open()
    assert spawner.procs == [] and not w.is_open


def test_missing_keyboard_still_opens_the_browser(caplog):
    spawner = Spawner(missing="wvkbd-mobintl")
    w = window(spawner)
    w.open()
    assert w.is_open and len(spawner.procs) == 1
    assert "keyboard" in caplog.text
    w.close()


@pytest.mark.parametrize("url", ["file:///etc/passwd", "javascript:alert(1)", "neverssl.com", "--flag", "http://", ""])
def test_url_must_be_http(url):
    spawner = Spawner()
    with pytest.raises(ValueError):
        window(spawner).open(url)
    assert spawner.procs == []


def test_spawn_discards_output(monkeypatch):
    seen = {}
    monkeypatch.setattr(subprocess, "Popen", lambda args, **kw: seen.update(args=args, **kw))
    spawn(["x"])
    assert seen == {
        "args": ["x"],
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }


def test_config_defaults_and_overrides():
    c = load_config({})
    assert c.portal_browser == ""
    assert list(c.portal_args) == FLAGS
    assert c.portal_keyboard is True and c.portal_keyboard_cmd == ("wvkbd-mobintl",)
    c = load_config(
        {
            "STOCKTICKER_PORTAL_BROWSER": "/opt/chromium",
            "STOCKTICKER_PORTAL_ARGS": "--a '--b=c d'",
            "STOCKTICKER_PORTAL_KEYBOARD": "0",
            "STOCKTICKER_PORTAL_KEYBOARD_CMD": "kbd -L 200",
        }
    )
    assert c.portal_browser == "/opt/chromium" and c.portal_args == ("--a", "--b=c d")
    assert c.portal_keyboard is False and c.portal_keyboard_cmd == ("kbd", "-L", "200")


async def _client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1")


async def test_portal_routes_and_shutdown(config):
    spawner = Spawner()
    portal = window(spawner)
    app = create_app(config, deps=Deps(source=FakeSource(seed=1), portal=portal))
    async with app.router.lifespan_context(app):
        async with await _client(app) as api:
            assert (await api.post("/api/wifi/portal/open")).status_code == 204
            assert portal.is_open
            assert (await api.post("/api/wifi/portal/close")).status_code == 204
            assert not portal.is_open
            await api.post("/api/wifi/portal/open")
    assert not portal.is_open  # closed on shutdown


async def test_portal_open_failure_is_a_code(config):
    portal = window(Spawner(), which=lambda n: None)
    app = create_app(config, deps=Deps(source=FakeSource(seed=1), portal=portal))
    async with await _client(app) as api:
        r = await api.post("/api/wifi/portal/open")
    assert r.status_code == 500 and r.json() == {"code": "failed"}


async def test_fake_hw_portal_starts_no_process(config, monkeypatch):
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("real process started"))
    app = create_app(config)
    async with await _client(app) as api:
        assert (await api.post("/api/wifi/portal/open")).status_code == 204
        assert app.state.portal.is_open
        assert (await api.post("/api/wifi/portal/close")).status_code == 204
    assert not app.state.portal.is_open
    assert Path(app.state.config.data_dir).is_dir()
