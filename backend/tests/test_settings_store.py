from __future__ import annotations

import json

import pytest

from stockticker.settings import Settings
from stockticker.settings_store import SettingsStore


def test_missing_file_gives_defaults(tmp_path):
    r = SettingsStore(tmp_path / "settings.json").load()
    assert r.source == "defaults"


def test_roundtrip(tmp_path):
    p = tmp_path / "settings.json"
    saved = Settings(timezone="Asia/Tokyo", wifi_country="GB")
    store = SettingsStore(p)
    store.save(saved)
    assert store.current == saved
    r = SettingsStore(p).load()
    assert r.source == "file"
    assert r.settings == saved


def test_truncated_file_falls_back_to_backup(tmp_path):
    s = SettingsStore(p := tmp_path / "settings.json")
    s.save(Settings(timezone="Europe/London"))
    s.save(Settings(timezone="Asia/Tokyo"))
    p.write_bytes(p.read_bytes()[:10])
    r = SettingsStore(p).load()
    assert r.source == "backup" and r.settings.timezone == "Europe/London"


@pytest.mark.parametrize("junk", [b"", b"\x00\x00\x00", b"{not json", b'{"stocks": 5}'])
def test_both_corrupt_gives_defaults(tmp_path, junk):
    (tmp_path / "settings.json").write_bytes(junk)
    (tmp_path / "settings.json.bak").write_bytes(junk)
    store = SettingsStore(tmp_path / "settings.json")
    assert store.load().source == "defaults"
    assert store.current == Settings()


def test_save_never_overwrites_good_backup_with_corrupt_current(tmp_path):
    s = SettingsStore(p := tmp_path / "settings.json")
    s.save(Settings(timezone="Europe/London"))
    s.save(Settings(timezone="Asia/Tokyo"))  # .bak now holds London
    good_bak = (tmp_path / "settings.json.bak").read_bytes()
    p.write_bytes(b"{garbage")
    s.save(Settings(timezone="America/New_York"))
    assert (tmp_path / "settings.json.bak").read_bytes() == good_bak
    assert SettingsStore(p).load().settings.timezone == "America/New_York"


def test_save_backs_up_previous_valid_file(tmp_path):
    s = SettingsStore(tmp_path / "settings.json")
    s.save(Settings(timezone="Europe/London"))
    s.save(Settings(timezone="Asia/Tokyo"))
    bak = json.loads((tmp_path / "settings.json.bak").read_text("utf-8"))
    assert bak["timezone"] == "Europe/London"


def test_future_schema_version_is_not_silently_loaded(tmp_path):
    p = tmp_path / "settings.json"
    s = SettingsStore(p)
    s.save(Settings(timezone="Europe/London"))
    s.save(Settings(timezone="Asia/Tokyo"))  # bak = London
    future = json.dumps({"schema_version": 99, "timezone": "Asia/Tokyo"}).encode()
    p.write_bytes(future)
    r = SettingsStore(p).load()
    assert r.source == "backup" and r.settings.timezone == "Europe/London"
    assert p.read_bytes() == future

    (tmp_path / "settings.json.bak").unlink()
    r = SettingsStore(p).load()
    assert r.source == "defaults"
    assert p.read_bytes() == future
