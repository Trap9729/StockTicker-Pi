from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Config:
    data_dir: Path
    static_dir: Path
    run_dir: Path
    repo: str
    version: str
    fake_source: bool
    fake_hw: bool
    calibrate_script: Path
    sway_output: str = "HDMI-A-1"

    @property
    def settings_path(self) -> Path:
        return self.data_dir / "settings.json"

    @property
    def cache_path(self) -> Path:
        return self.data_dir / "cache" / "quotes.json"

    @property
    def update_dir(self) -> Path:
        return self.data_dir / "update"

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.cache_path.parent, self.update_dir):
            d.mkdir(parents=True, exist_ok=True)


def load_config(env: Mapping[str, str] = os.environ) -> Config:
    version = (REPO_ROOT / "VERSION").read_text("utf-8").strip()
    return Config(
        data_dir=Path(env.get("STOCKTICKER_DATA_DIR", "/data")),
        static_dir=Path(env.get("STOCKTICKER_STATIC", str(REPO_ROOT / "frontend"))),
        run_dir=Path(env.get("STOCKTICKER_RUN_DIR", "/run/stockticker")),
        repo=env.get("STOCKTICKER_REPO", ""),
        version=version,
        fake_source=env.get("STOCKTICKER_FAKE_SOURCE") == "1",
        fake_hw=env.get("STOCKTICKER_FAKE_HW") == "1",
        sway_output=env.get("STOCKTICKER_SWAY_OUTPUT", "HDMI-A-1"),
        calibrate_script=Path(
            env.get("STOCKTICKER_CALIBRATE", "/opt/stockticker/deploy/touch-calibrate.py")
        ),
    )
