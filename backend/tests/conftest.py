from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from stockticker.app import create_app
from stockticker.config import REPO_ROOT, Config


@pytest.fixture
def config(tmp_path: Path) -> Config:
    cfg = Config(
        data_dir=tmp_path / "data",
        static_dir=REPO_ROOT / "frontend",
        run_dir=tmp_path / "run",
        repo="",
        version=(REPO_ROOT / "VERSION").read_text("utf-8").strip(),
        fake_source=True,
        fake_hw=True,
        calibrate_script=tmp_path / "touch-calibrate.py",
    )
    cfg.ensure_dirs()
    return cfg


@pytest.fixture
async def client(config: Config):
    app = create_app(config)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as c:
        yield c
