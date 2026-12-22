from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import asdict, dataclass
from functools import partial
from typing import Literal

import httpx
from fastapi import FastAPI, Query, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .alerts import AlertEngine
from .cache import QuoteCache
from .clock import time_synced as ntp_synced
from .config import Config
from .display import Display, FakeDisplay, SwayDisplay, TouchWaker
from .events import EventBus
from .night import NightController
from .poller import Poller
from .portal import FakeProcess, PortalError, PortalWindow, spawn
from .proc import CmdResult, run_c_locale
from .quotes.fake import FakeSource
from .quotes.model import QuoteSource, SourceError
from .quotes.yahoo import YahooSource
from .settings import Settings, preserve_backend_state
from .settings_store import SettingsStore
from .system import BgFactory, CalibrationBusy, Calibrator, about, default_run_bg
from .updates import InstallError, UpdateManager
from .wifi import Eap, FakeWifi, Wifi, WifiError

log = logging.getLogger(__name__)

ERR_NO_YAHOO = "Ingen kontakt med Yahoo"
ERR_BUSY = "Uppdatering pågår"
ERR_NOT_AVAILABLE = "Ingen ny version att installera"
SSE_KEEPALIVE_S = 15.0
WIFI_CHECK_S = 60.0
_UUID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
_HOST = r"(\[[0-9a-fA-F:]+\]|[^\s:/@\[\]]+)(:\d+)?"  # host[:port]; group 1 is the name
_SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


class VersionBody(BaseModel):
    version: str


class EnterpriseBody(BaseModel):
    identity: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=1, max_length=256)
    eap: Eap


class ConnectBody(BaseModel):
    ssid: str = Field(min_length=1, max_length=64)
    password: str | None = Field(default=None, max_length=256)
    hidden: bool = False
    enterprise: EnterpriseBody | None = None


class PriorityBody(BaseModel):
    priority: int = Field(ge=-999, le=999)  # NetworkManager's range


class CountryBody(BaseModel):
    cc: str = Field(pattern=r"^[A-Z]{2}$")


@dataclass
class Deps:
    """Injectable collaborators; None means "build the production default in create_app".

    night_state defaults to the night controller's state; time_synced to timedatectl (always
    True with fake hardware). wifi and portal default to nmcli and Chromium, or to in-memory
    fakes with fake hardware.
    """

    source: QuoteSource | None = None
    clock: Callable[[], float] = time.time
    night_state: Callable[[], str] | None = None  # "day" | "dim" | "off"
    time_synced: Callable[[], Awaitable[bool]] | None = None
    display: Display | None = None
    update_client: httpx.AsyncClient | None = None  # GitHub API client (tests inject a MockTransport)
    run: Callable[[list[str]], CmdResult] = run_c_locale  # external commands (systemctl, ...)
    run_bg: BgFactory = default_run_bg  # long-running child processes (calibration)
    wifi: Wifi | FakeWifi | None = None
    portal: PortalWindow | None = None


class LocalOnly:
    """There is no login, and the captive-portal window shows pages we do not trust.

    - Host must be one of ours: a hotel's DNS can point its own name at 127.0.0.1 (rebinding)
      and would then be same-origin with the app.
    - A change needs our own Origin (or none): a POST without a body is sent cross-site
      without asking first.
    - No page may put ours in a frame.

    Plain ASGI, so that the event stream passes through untouched.
    """

    def __init__(self, app: ASGIApp, allowed_hosts: tuple[str, ...]) -> None:
        self.app = app
        self.allowed = frozenset(allowed_hosts)

    def _ours(self, value: str, prefix: str = "") -> bool:
        m = re.fullmatch(re.escape(prefix) + _HOST, value)
        return m is not None and m.group(1).lower() in self.allowed

    def _refusal(self, scope: Scope) -> JSONResponse | None:
        headers = Headers(scope=scope)
        if not self._ours(headers.get("host", "")):
            return JSONResponse({"code": "bad_host"}, status_code=400)
        if scope["method"] not in _SAFE_METHODS:
            origin = headers.get("origin")
            if headers.get("sec-fetch-site") == "cross-site" or (
                origin is not None and not self._ours(origin, "http://")
            ):
                return JSONResponse({"code": "forbidden"}, status_code=403)
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_unframeable(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Content-Security-Policy"] = "frame-ancestors 'none'"
                headers["X-Frame-Options"] = "DENY"
            await send(message)

        await (self._refusal(scope) or self.app)(scope, receive, send_unframeable)


class FreshStaticFiles(StaticFiles):
    """The frontend, revalidated on every load (ETag / Last-Modified still answer 304).

    Without this Chromium may reuse cached modules after an update: a mix of old and new files,
    or old JavaScript reporting the new version healthy.
    """

    def file_response(self, *args, **kwargs) -> Response:
        response = super().file_response(*args, **kwargs)  # a FileResponse or a 304
        response.headers["Cache-Control"] = "no-cache"
        return response


async def sse_stream(bus: EventBus, version: str, keepalive: float = SSE_KEEPALIVE_S) -> AsyncIterator[str]:
    """First event is `hello` with the backend version: the page reloads when it changed."""
    q = bus.subscribe()
    try:
        yield f"data: {json.dumps({'type': 'hello', 'version': version}, separators=(',', ':'))}\n\n"
        while True:
            try:
                event = await asyncio.wait_for(q.get(), keepalive)
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"  # keeps proxies and the kiosk's EventSource alive
                continue
            yield f"data: {json.dumps(event, separators=(',', ':'))}\n\n"
    finally:
        bus.unsubscribe(q)


def create_app(config: Config, *, deps: Deps | None = None) -> FastAPI:
    deps = deps or Deps()

    http_client: httpx.AsyncClient | None = None
    source = deps.source
    if source is None:
        if config.fake_source:
            source = FakeSource(clock=deps.clock)
        else:
            http_client = httpx.AsyncClient(timeout=15.0)
            source = YahooSource(http_client, deps.clock)

    update_client = deps.update_client
    if update_client is None:
        if http_client is None:
            http_client = httpx.AsyncClient(timeout=15.0)
        update_client = http_client

    async def _always_synced() -> bool:
        return True

    time_synced = deps.time_synced or (_always_synced if config.fake_hw else partial(ntp_synced, deps.run))
    display = deps.display or (FakeDisplay() if config.fake_hw else SwayDisplay(config.sway_output, run=deps.run))
    night_state = deps.night_state or (lambda: night.state)  # `night` is built below, after the alerts

    bus = EventBus()
    store = SettingsStore(config.settings_path)
    loaded = store.load()
    # A first boot has no settings file at all: that is not a read failure, so no notice.
    settings_source = loaded.source
    if settings_source == "defaults" and not config.settings_path.exists() and not store.backup_path.exists():
        settings_source = "file"
    cache = QuoteCache(config.cache_path)
    cache.load()
    alerts = AlertEngine(store, bus, is_night=lambda: night_state() != "day", clock=deps.clock)
    night = NightController(lambda: store.current, display, alerts, time_synced, bus, clock=deps.clock)
    poller = Poller(source, lambda: store.current, cache, bus, alerts.on_quote, clock=deps.clock)

    updates = UpdateManager(config, update_client, run=deps.run, bus=bus)
    install_lock = asyncio.Lock()
    calibrator = Calibrator(config.calibrate_script, deps.run_bg, bus)
    wifi = deps.wifi or (FakeWifi() if config.fake_hw else Wifi(run_c_locale))
    portal = deps.portal or PortalWindow(
        FakeProcess if config.fake_hw else spawn,
        browser=config.portal_browser or ("chromium" if config.fake_hw else ""),
        args=config.portal_args,
        keyboard=config.portal_keyboard,
        keyboard_cmd=config.portal_keyboard_cmd,
    )
    wifi_lock = asyncio.Lock()  # one change at a time; reads and scans are not held back

    async def publish_wifi_status() -> dict:
        status = asdict(await asyncio.to_thread(wifi.status))
        bus.publish({"type": "wifi", "status": status})
        return status

    async def check_wifi() -> None:
        while True:
            try:
                await publish_wifi_status()
            except Exception:
                log.exception("wifi check failed")
            await asyncio.sleep(WIFI_CHECK_S)

    async def apply_saved_country() -> None:
        async with wifi_lock:
            try:
                await asyncio.to_thread(wifi.set_country, store.current.wifi_country)
            except WifiError as e:
                log.warning("could not set the wifi country: %s", e.code)
            except Exception:
                log.exception("could not set the wifi country")

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        task = asyncio.create_task(poller.run(), name="poller")
        app.state.poller_task = task
        updates.start_polling()  # the updater may have restarted us mid-install
        night_task = asyncio.create_task(night.run(), name="night")
        app.state.night_task = night_task
        wifi_tasks = [asyncio.create_task(check_wifi(), name="wifi")]
        app.state.wifi_task = wifi_tasks[0]
        if not config.fake_hw:  # the radio forgets its country at every boot
            wifi_tasks.append(asyncio.create_task(apply_saved_country(), name="wifi-country"))
        waker = None if config.fake_hw else TouchWaker(night.wake)
        if waker is not None:
            waker.start()
        try:
            yield
        finally:
            if waker is not None:
                waker.stop()
            for wifi_task in wifi_tasks:
                wifi_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await wifi_task
            try:
                await asyncio.to_thread(portal.close)
            except Exception:
                log.exception("could not close the portal window")
            night_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await night_task
            await night.close()
            await updates.stop()
            await calibrator.cancel()
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            try:
                cache.flush()
            except Exception:
                log.exception("final cache flush failed")
            if http_client is not None:
                await http_client.aclose()

    app = FastAPI(title="StockTicker", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.add_middleware(LocalOnly, allowed_hosts=config.allowed_hosts)
    app.state.config = config
    app.state.deps = deps
    app.state.bus = bus
    app.state.store = store
    app.state.cache = cache
    app.state.alerts = alerts
    app.state.night = night
    app.state.poller = poller
    app.state.source = source
    app.state.updates = updates
    app.state.calibrator = calibrator
    app.state.wifi = wifi
    app.state.portal = portal
    app.state.settings_source = settings_source
    background: set[asyncio.Task] = set()  # strong refs so fire-and-forget tasks are not collected

    @app.get("/api/health")
    async def health() -> dict:
        return {"ok": True, "version": config.version}

    @app.get("/api/state")
    async def state() -> dict:
        return {
            "version": config.version,
            "settings": store.current.model_dump(mode="json"),
            "settings_source": app.state.settings_source,
            "quotes": {sym: q.to_json() for sym, q in cache.quotes.items()},
            "series": [s.to_json() for s in cache.series.values()],
            "source": {**asdict(poller.status), "symbol_errors": dict(poller.symbol_errors)},
            "alerts": [a.to_json() for a in alerts.active],
            "night": night_state(),
            "time_synced": bool(await time_synced()),
        }

    @app.put("/api/settings")
    async def put_settings(settings: Settings) -> dict:
        before = {s.symbol for s in store.current.stocks}
        settings = preserve_backend_state(settings, store.current)  # `armed` belongs to the alert engine
        store.save(settings)
        app.state.settings_source = "file"  # a good file is on disk now: stop warning on page loads
        out = settings.model_dump(mode="json")
        bus.publish({"type": "settings", "settings": out})
        if {s.symbol for s in settings.stocks} != before:
            task = asyncio.create_task(poller.refresh_now())
            background.add(task)
            task.add_done_callback(background.discard)
        return out

    @app.get("/api/search", response_model=None)
    async def search(q: str = "") -> Response | list[dict]:
        text = q.strip()
        if len(text) < 2:
            return []
        try:
            return [asdict(h) for h in await source.search(text)]
        except SourceError:
            return JSONResponse({"error": ERR_NO_YAHOO}, status_code=502)

    @app.get("/api/series/{symbol}", response_model=None)
    async def get_series(symbol: str, period: Literal["1d", "5d", "1mo", "1y"] = Query("1d")) -> Response | dict:
        cached = cache.series.get((symbol, period))
        if cached is not None:
            return cached.to_json()
        try:
            series = await source.series(symbol, period)
        except SourceError:
            return JSONResponse({"error": ERR_NO_YAHOO}, status_code=502)
        cache.put_series(series)
        return series.to_json()

    @app.post("/api/alerts/{alert_id}/ack", status_code=204)
    async def ack(alert_id: str) -> Response:
        alerts.ack(alert_id)
        return Response(status_code=204)

    @app.post("/api/display/wake", status_code=204)
    async def display_wake() -> Response:
        night.wake()
        return Response(status_code=204)

    @app.get("/api/update/check")
    async def update_check() -> dict:
        return await updates.check()

    @app.post("/api/update/install", status_code=202, response_model=None)
    async def update_install(body: VersionBody) -> Response | dict:
        # One install at a time, guard to request: a second POST waits here and then finds the
        # first request pending (409) instead of overwriting request.json while the check awaits.
        async with install_lock:
            if updates.is_busy():
                return JSONResponse({"error": ERR_BUSY}, status_code=409)
            # Only what GitHub offers right now and is newer: never a version the client made up.
            check = await updates.check()
            if not check.get("available") or check.get("latest") != body.version:
                return JSONResponse({"error": ERR_NOT_AVAILABLE}, status_code=409)
            try:
                await asyncio.to_thread(updates.request_install, body.version)  # systemctl can take seconds
            except InstallError as e:
                return JSONResponse({"error": str(e)}, status_code=500)
            updates.start_polling()
            return updates.status()

    @app.get("/api/update/status")
    async def update_status() -> dict:
        return updates.status()

    @app.post("/api/health/ui", status_code=204)
    async def health_ui(body: VersionBody) -> Response:
        updates.mark_ui_healthy(body.version)
        return Response(status_code=204)

    @app.get("/api/system/about")
    async def system_about() -> dict:
        # The IP lookup is a local socket call, no network traffic, so it is fine on the loop.
        return about(config, poller.status, poller.symbol_errors)

    @app.post("/api/system/calibrate", status_code=202, response_model=None)
    async def calibrate_start() -> Response | dict:
        try:
            await calibrator.start()
        except CalibrationBusy:
            return JSONResponse({"error": "Kalibrering pågår redan"}, status_code=409)
        except OSError:
            log.exception("could not start calibration")
            return JSONResponse({"error": "Kunde inte starta kalibreringen"}, status_code=500)
        return {"ok": True}

    @app.post("/api/system/calibrate/cancel", status_code=204)
    async def calibrate_cancel() -> Response:
        await calibrator.cancel()
        return Response(status_code=204)

    @app.exception_handler(WifiError)
    async def wifi_error(request: Request, exc: WifiError) -> JSONResponse:
        return JSONResponse({"code": exc.code}, status_code=400)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> Response:
        # The default answer echoes the input, which for Wi-Fi includes the password.
        if request.url.path.startswith("/api/wifi"):
            return JSONResponse({"code": "invalid"}, status_code=400)
        return await request_validation_exception_handler(request, exc)

    def busy() -> JSONResponse:
        return JSONResponse({"code": "busy"}, status_code=409)

    def invalid() -> JSONResponse:
        return JSONResponse({"code": "invalid"}, status_code=400)

    # nmcli can take 45 s: every Wifi and portal call runs in a thread.
    @app.get("/api/wifi")
    async def wifi_get() -> dict:
        status, saved = await asyncio.gather(asyncio.to_thread(wifi.status), asyncio.to_thread(wifi.saved))
        # portal_open: a page that has just loaded must know whether to draw the "Klar" bar.
        return {"status": asdict(status), "saved": [asdict(s) for s in saved], "portal_open": portal.is_open}

    @app.post("/api/wifi/scan")
    async def wifi_scan() -> list[dict]:
        return [asdict(n) for n in await asyncio.to_thread(wifi.scan)]

    @app.post("/api/wifi/connect", response_model=None)
    async def wifi_connect(body: ConnectBody) -> Response | dict:
        # A second connect is refused, not queued: the user would not know which one won.
        if wifi_lock.locked():
            return busy()
        async with wifi_lock:
            e = body.enterprise
            if e is not None:
                await asyncio.to_thread(
                    wifi.connect_enterprise, body.ssid, e.identity, e.password, e.eap, body.hidden
                )
            else:
                await asyncio.to_thread(wifi.connect_psk, body.ssid, body.password, body.hidden)
            return await publish_wifi_status()

    @app.post("/api/wifi/{uuid}/activate", response_model=None)
    async def wifi_activate(uuid: str) -> Response | dict:
        if not _UUID.fullmatch(uuid):
            return invalid()
        if wifi_lock.locked():
            return busy()
        async with wifi_lock:
            await asyncio.to_thread(wifi.activate, uuid)
            return await publish_wifi_status()

    @app.delete("/api/wifi/{uuid}", status_code=204, response_model=None)
    async def wifi_forget(uuid: str) -> Response:
        if not _UUID.fullmatch(uuid):
            return invalid()
        async with wifi_lock:
            await asyncio.to_thread(wifi.forget, uuid)
            await publish_wifi_status()
        return Response(status_code=204)

    @app.put("/api/wifi/{uuid}/priority", status_code=204, response_model=None)
    async def wifi_priority(uuid: str, body: PriorityBody) -> Response:
        if not _UUID.fullmatch(uuid):
            return invalid()
        async with wifi_lock:
            await asyncio.to_thread(wifi.set_priority, uuid, body.priority)
        return Response(status_code=204)

    @app.put("/api/wifi/country", status_code=204)
    async def wifi_country(body: CountryBody) -> Response:
        async with wifi_lock:
            await asyncio.to_thread(wifi.set_country, body.cc)  # not saved if it cannot be applied
            settings = store.current.model_copy(update={"wifi_country": body.cc})
            store.save(settings)
            app.state.settings_source = "file"
            bus.publish({"type": "settings", "settings": settings.model_dump(mode="json")})
        return Response(status_code=204)

    @app.post("/api/wifi/portal/open", status_code=204, response_model=None)
    async def portal_open() -> Response:
        try:
            await asyncio.to_thread(portal.open)
        except PortalError:
            log.exception("could not open the portal window")
            return JSONResponse({"code": "failed"}, status_code=500)
        return Response(status_code=204)

    @app.post("/api/wifi/portal/close", status_code=204)
    async def portal_close() -> Response:
        await asyncio.to_thread(portal.close)
        return Response(status_code=204)

    @app.get("/api/events")
    async def events(request: Request) -> StreamingResponse:
        return StreamingResponse(
            sse_stream(bus, config.version),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # Mounted last: Starlette matches in registration order, so /api/* routes win.
    app.mount("/", FreshStaticFiles(directory=config.static_dir, html=True), name="static")
    return app
