"""Is the system clock trustworthy? The Pi has no RTC: until NTP has answered after a boot,
the local time may be days behind, so nothing time-of-day based may act on it."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from .proc import CmdResult, run_c_locale


async def time_synced(run: Callable[[list[str]], CmdResult] = run_c_locale) -> bool:
    r = await asyncio.to_thread(run, ["timedatectl", "show", "-p", "NTPSynchronized", "--value"])
    return r.returncode == 0 and r.stdout.strip() == "yes"
