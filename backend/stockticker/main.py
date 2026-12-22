"""Production entry point: a zero-argument app factory reading the environment.

The systemd unit (deploy/stockticker.service) runs::

    uvicorn --app-dir /data/app/current/backend stockticker.main:app --factory --host 127.0.0.1 --port 8080

The backend package is not pip-installed: --app-dir puts the release's backend/ on sys.path.

`create_app` needs a `Config`, so it cannot be used with `--factory` directly.
"""

from __future__ import annotations

import logging

from fastapi import FastAPI

from .app import create_app
from .config import load_config


def app() -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    return create_app(load_config())
