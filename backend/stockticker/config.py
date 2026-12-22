from __future__ import annotations

import os
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

REPO_ROOT = Path(__file__).resolve().parents[2]

# Captive-portal window. Assumed on the PC, to be verified on the Pi (docs/spike-results.md).
PORTAL_ARGS = (
    "--user-data-dir=/tmp/stockticker-portal",
    "--class=stockticker-portal",
    "--no-first-run",
    "--ozone-platform=wayland",
)
PORTAL_KEYBOARD_CMD = ("wvkbd-mobintl",)

ALLOWED_HOSTS = ("127.0.0.1", "localhost")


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
    portal_browser: str = ""  # empty = chromium-browser or chromium, whichever is on PATH
    portal_args: tuple[str, ...] = PORTAL_ARGS
    portal_keyboard: bool = True
    portal_keyboard_cmd: tuple[str, ...] = PORTAL_KEYBOARD_CMD
    allowed_hosts: tuple[str, ...] = ALLOWED_HOSTS  # Host names the API answers to, any port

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


def _command(env: Mapping[str, str], key: str, default: tuple[str, ...]) -> tuple[str, ...]:
    """A list of arguments written as in a shell (quotes allowed); never run through one."""
    return tuple(shlex.split(env.get(key, ""))) or default


def _hosts(text: str) -> tuple[str, ...]:
    """Comma separated host names, without ports."""
    return tuple(h.strip().lower() for h in text.split(",") if h.strip()) or ALLOWED_HOSTS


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
        portal_browser=env.get("STOCKTICKER_PORTAL_BROWSER", ""),
        portal_args=_command(env, "STOCKTICKER_PORTAL_ARGS", PORTAL_ARGS),
        portal_keyboard=env.get("STOCKTICKER_PORTAL_KEYBOARD", "1") != "0",
        portal_keyboard_cmd=_command(env, "STOCKTICKER_PORTAL_KEYBOARD_CMD", PORTAL_KEYBOARD_CMD),
        allowed_hosts=_hosts(env.get("STOCKTICKER_ALLOWED_HOSTS", "")),
        calibrate_script=Path(
            env.get("STOCKTICKER_CALIBRATE", "/opt/stockticker/deploy/touch-calibrate.py")
        ),
    )
