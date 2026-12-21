"""Power-safe settings persistence.

A power cut can leave settings.json truncated or garbage. load() therefore never raises:
current file -> .bak -> defaults. save() keeps the previous *valid* file as .bak, and never
copies a corrupt current file over a good backup.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .atomic import atomic_write_bytes, atomic_write_json
from .settings import Settings, migrate

log = logging.getLogger(__name__)


@dataclass
class LoadResult:
    settings: Settings
    source: Literal["file", "backup", "defaults"]


def _parse(data: bytes) -> Settings:
    """Raise on anything that is not a valid, supported settings document."""
    raw = json.loads(data.decode("utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("settings root must be an object")
    return Settings.model_validate(migrate(raw))


class SettingsStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.backup_path = self.path.with_suffix(".json.bak")
        self.current: Settings = Settings()

    def _try(self, p: Path) -> Settings | None:
        try:
            return _parse(p.read_bytes())
        except FileNotFoundError:
            return None
        except Exception as e:  # corrupt, truncated, wrong types, future schema, unreadable
            log.warning("ignoring unusable settings file %s: %s", p, e)
            return None

    def load(self) -> LoadResult:
        for p, source in ((self.path, "file"), (self.backup_path, "backup")):
            s = self._try(p)
            if s is not None:
                self.current = s
                return LoadResult(s, source)  # type: ignore[arg-type]
        self.current = Settings()
        return LoadResult(self.current, "defaults")

    def save(self, settings: Settings) -> None:
        try:
            data = self.path.read_bytes()
            _parse(data)
        except Exception:
            pass  # missing or invalid current file: keep the existing backup as is
        else:
            atomic_write_bytes(self.backup_path, data)
        atomic_write_json(self.path, settings.model_dump(mode="json"))
        self.current = settings
