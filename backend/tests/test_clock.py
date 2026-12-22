from __future__ import annotations

import threading

import pytest

from stockticker.clock import time_synced
from stockticker.proc import CmdResult


def runner(result: CmdResult, calls: list):
    def run(args: list[str]) -> CmdResult:
        calls.append((args, threading.current_thread() is threading.main_thread()))
        return result

    return run


async def test_asks_timedatectl_off_the_event_loop():
    calls: list = []
    assert await time_synced(runner(CmdResult(0, "yes\n", ""), calls)) is True
    assert calls == [(["timedatectl", "show", "-p", "NTPSynchronized", "--value"], False)]


@pytest.mark.parametrize(
    "result",
    [CmdResult(0, "no\n", ""), CmdResult(0, "", ""), CmdResult(1, "yes\n", "boom"), CmdResult(127, "", "not found")],
)
async def test_anything_but_yes_is_unsynced(result):
    assert await time_synced(runner(result, [])) is False
