from pathlib import Path

from stockticker.config import load_config

VERSION = (Path(__file__).parents[2] / "VERSION").read_text("utf-8").strip()


def test_defaults():
    c = load_config({})
    assert c.data_dir == Path("/data")
    assert c.run_dir == Path("/run/stockticker")
    assert c.version == VERSION
    assert c.fake_source is False and c.fake_hw is False
    assert c.sway_output == "HDMI-A-1"
    assert c.settings_path == Path("/data/settings.json")
    assert c.cache_path == Path("/data/cache/quotes.json")
    assert c.update_dir == Path("/data/update")


def test_fake_flags():
    assert load_config({"STOCKTICKER_FAKE_SOURCE": "1"}).fake_source is True
    assert load_config({"STOCKTICKER_FAKE_HW": "1"}).fake_hw is True


def test_env_overrides(tmp_path):
    c = load_config({"STOCKTICKER_DATA_DIR": str(tmp_path), "STOCKTICKER_SWAY_OUTPUT": "DSI-1"})
    assert c.data_dir == tmp_path and c.sway_output == "DSI-1"


def test_ensure_dirs(tmp_path):
    c = load_config({"STOCKTICKER_DATA_DIR": str(tmp_path / "d")})
    c.ensure_dirs()
    assert c.cache_path.parent.is_dir() and c.update_dir.is_dir()
