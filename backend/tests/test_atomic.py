import json
import os

import pytest

from stockticker.atomic import atomic_write_json


def test_atomic_write_replaces_whole_file(tmp_path):
    p = tmp_path / "s.json"
    atomic_write_json(p, {"a": 1})
    atomic_write_json(p, {"a": 2})
    assert json.loads(p.read_text("utf-8")) == {"a": 2}
    assert [x.name for x in tmp_path.iterdir()] == ["s.json"]  # no tmp leftovers


def test_atomic_write_keeps_old_file_if_write_fails(tmp_path, monkeypatch):
    p = tmp_path / "s.json"
    atomic_write_json(p, {"a": 1})
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("boom")))
    with pytest.raises(OSError):
        atomic_write_json(p, {"a": 2})
    assert json.loads(p.read_text("utf-8")) == {"a": 1}
    assert [x.name for x in tmp_path.iterdir()] == ["s.json"]


def test_atomic_write_json_is_utf8_unescaped(tmp_path):
    p = tmp_path / "s.json"
    atomic_write_json(p, {"namn": "Åska"})
    assert "Åska" in p.read_text("utf-8")


@pytest.mark.skipif(os.name == "nt", reason="directory fsync is POSIX-only")
def test_atomic_write_fsyncs_file_and_directory(tmp_path, monkeypatch):
    calls = []
    real = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: (calls.append(fd), real(fd))[1])
    atomic_write_json(tmp_path / "s.json", {"a": 1})
    assert len(calls) == 2  # file, then parent directory
