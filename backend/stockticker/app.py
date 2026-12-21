from __future__ import annotations

from dataclasses import dataclass

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .config import Config


@dataclass
class Deps:
    """Injectable collaborators. Later tasks add fields (source, wifi runner, display, clock)
    so tests can swap in fakes; the defaults for production are built in create_app."""


def create_app(config: Config, *, deps: Deps | None = None) -> FastAPI:
    app = FastAPI(title="StockTicker", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.config = config
    app.state.deps = deps or Deps()

    @app.get("/api/health")
    async def health() -> dict:
        return {"ok": True, "version": config.version}

    # Mounted last: Starlette matches in registration order, so /api/* routes win.
    app.mount("/", StaticFiles(directory=config.static_dir, html=True), name="static")
    return app
