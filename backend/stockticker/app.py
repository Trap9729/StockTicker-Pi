from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import asdict, dataclass
from functools import partial
from typing import Literal

import httpx
from fastapi import FastAPI, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .alerts import AlertEngine
from .cache import QuoteCache
from .clock import time_synced as ntp_synced
from .config import Config
from .display import Display, FakeDisplay, SwayDisplay, TouchWaker
from .events import EventBus
from .night import NightController
from .poller import Poller
from .proc import CmdResult, run_cmd
from .quotes.fake import FakeSource
from .quotes.model import QuoteSource, SourceError
from .quotes.yahoo import YahooSource
from .settings import Settings, preserve_backend_state
from .settings_store import SettingsStore
from .system import BgFactory, CalibrationBusy, Calibrator, about, default_run_bg
from .updates import InstallError, UpdateManager

log = logging.getLogger(__name__)

ERR_NO_YAHOO = "Ingen kontakt med Yahoo"
ERR_BUSY = "Uppdatering pågår"
ERR_NOT_AVAILABLE = "Ingen ny version att installera"
SSE_KEEPALIVE_S = 15.0


class VersionBody(BaseModel):
    version: str


@dataclass
class Deps:
    """Injectable collaborators; None means "build the production default in create_app".

    night_state defaults to the night controller's state; time_synced to timedatectl (always
    True with fake hardware). Later tasks add a Wi-Fi runner, ...
    """

    source: QuoteSource | None = None
    clock: Callable[[], float] = time.time
    night_state: Callable[[], str] | None = None  # "day" | "dim" | "off"
    time_synced: Callable[[], Awaitable[bool]] | None = None
    display: Display | None = None
    update_client: httpx.AsyncClient | None = None  # GitHub API client (tests inject a MockTransport)
    run: Callable[[list[str]], CmdResult] = run_cmd  # external commands (systemctl, ...)
    run_bg: BgFactory = default_run_bg  # long-running child processes (calibration)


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

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        task = asyncio.create_task(poller.run(), name="poller")
        app.state.poller_task = task
        updates.start_polling()  # the updater may have restarted us mid-install
        night_task = asyncio.create_task(night.run(), name="night")
        app.state.night_task = night_task
        waker = None if config.fake_hw else TouchWaker(night.wake)
        if waker is not None:
            waker.start()
        try:
            yield
        finally:
            if waker is not None:
                waker.stop()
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

    @app.get("/api/events")
    async def events(request: Request) -> StreamingResponse:
        return StreamingResponse(
            sse_stream(bus, config.version),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # Mounted last: Starlette matches in registration order, so /api/* routes win.
    app.mount("/", StaticFiles(directory=config.static_dir, html=True), name="static")
    return app
