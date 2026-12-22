from __future__ import annotations

import asyncio
import sys
import textwrap

import httpx
import pytest

from stockticker.app import Deps, create_app
from stockticker.events import EventBus
from stockticker.quotes.fake import FakeSource
from stockticker.system import Calibrator, CalibrationBusy, about, local_ip


def _script(tmp_path, body: str):
    p = tmp_path / "fake-calibrate.py"
    p.write_text(textwrap.dedent(body), "utf-8")
    return p


async def run_bg(args):
    return await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE)


async def _drain(bus_queue, until, timeout=10):
    got = []
    while True:
        ev = await asyncio.wait_for(bus_queue.get(), timeout)
        got.append(ev)
        if until(ev):
            return got


async def test_calibrator_publishes_json_lines(tmp_path):
    script = _script(
        tmp_path,
        """
        print('{"corner": 0}', flush=True)
        print('not json', flush=True)
        print('{"corner": 1}', flush=True)
        print('{"done": true}', flush=True)
        """,
    )
    bus = EventBus()
    q = bus.subscribe()
    cal = Calibrator(script, run_bg, bus)
    await cal.start()
    got = await _drain(q, lambda e: e.get("done"))
    assert got == [
        {"type": "calibrate", "corner": 0},
        {"type": "calibrate", "corner": 1},
        {"type": "calibrate", "done": True},
    ]
    await cal.wait()
    assert not cal.running


async def test_calibrator_exit_without_done_is_error(tmp_path):
    script = _script(tmp_path, 'print(\'{"corner": 0}\', flush=True)\n')
    bus = EventBus()
    q = bus.subscribe()
    cal = Calibrator(script, run_bg, bus)
    await cal.start()
    got = await _drain(q, lambda e: "error" in e)
    assert got[-1] == {"type": "calibrate", "error": "Kalibreringen avbröts"}


async def test_calibrator_script_error_line_not_duplicated(tmp_path):
    script = _script(tmp_path, 'import json\nprint(json.dumps({"error": "Ingen pekskärm"}), flush=True)\nraise SystemExit(1)\n')
    bus = EventBus()
    q = bus.subscribe()
    cal = Calibrator(script, run_bg, bus)
    await cal.start()
    await cal.wait()
    got = [q.get_nowait() for _ in range(q.qsize())]
    assert got == [{"type": "calibrate", "error": "Ingen pekskärm"}]


async def test_only_one_calibration_at_a_time_and_cancel(tmp_path):
    script = _script(tmp_path, 'import time\nprint(\'{"corner": 0}\', flush=True)\ntime.sleep(30)\n')
    bus = EventBus()
    q = bus.subscribe()
    cal = Calibrator(script, run_bg, bus)
    await cal.start()
    with pytest.raises(CalibrationBusy):
        await cal.start()
    await _drain(q, lambda e: e.get("corner") == 0)
    await cal.cancel()
    assert not cal.running


async def test_cancel_when_idle_is_harmless(tmp_path):
    cal = Calibrator(tmp_path / "x.py", run_bg, EventBus())
    await cal.cancel()


def test_about_shape(config):
    from stockticker.poller import SourceStatus

    a = about(config, SourceStatus(), {"X": "boom"}, ip_fn=lambda: "10.0.0.5")
    assert a["version"] == config.version
    assert a["ip"] == "10.0.0.5"
    assert a["data_total_mb"] > 0 and a["data_free_mb"] >= 0
    assert a["source"]["ok"] is True
    assert a["source"]["symbol_errors"] == {"X": "boom"}


def test_local_ip_never_raises():
    ip = local_ip()
    assert ip is None or isinstance(ip, str)


@pytest.fixture
async def api(config, tmp_path):
    script = _script(tmp_path, 'import time\nprint(\'{"corner": 0}\', flush=True)\ntime.sleep(30)\n')
    from dataclasses import replace

    cfg = replace(config, calibrate_script=script)
    app = create_app(cfg, deps=Deps(source=FakeSource(seed=1), run_bg=run_bg))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as c:
        yield c
        await app.state.calibrator.cancel()


async def test_routes_about_and_calibrate(api):
    r = await api.get("/api/system/about")
    assert r.status_code == 200 and "version" in r.json() and "source" in r.json()
    assert (await api.post("/api/system/calibrate")).status_code == 202
    assert (await api.post("/api/system/calibrate")).status_code == 409
    assert (await api.post("/api/system/calibrate/cancel")).status_code == 204
    assert (await api.post("/api/system/calibrate")).status_code == 202


async def test_concurrent_start_spawns_exactly_one_process(tmp_path):
    script = _script(tmp_path, 'import time\ntime.sleep(30)\n')
    spawned = []

    async def slow_run_bg(args):
        await asyncio.sleep(0.05)  # a real spawn yields: this is where the race lived
        proc = await run_bg(args)
        spawned.append(proc)
        return proc

    cal = Calibrator(script, slow_run_bg, EventBus())
    results = await asyncio.gather(cal.start(), cal.start(), return_exceptions=True)
    try:
        assert len(spawned) == 1
        assert sum(isinstance(r, CalibrationBusy) for r in results) == 1
    finally:
        await cal.cancel()
