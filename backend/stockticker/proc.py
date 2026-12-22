"""Run an external command and never raise: callers look at the return code.

Shared by the update, Wi-Fi and night-mode code. Always an argument list, never a shell.
The app runs its commands with `run_c_locale`: nmcli's words are matched as text, and under
C/POSIX it prints non-ASCII network names as "?".
Async callers wrap it: `await asyncio.to_thread(run_cmd, [...])`.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class CmdResult:
    returncode: int
    stdout: str
    stderr: str


def run_cmd(args: list[str], timeout: float = 20.0, env: Mapping[str, str] | None = None) -> CmdResult:
    """`env` is added on top of this process's environment."""
    try:
        p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, env=None if env is None else {**os.environ, **env})
    except subprocess.TimeoutExpired:
        return CmdResult(124, "", "timeout")  # same code as coreutils `timeout`
    except FileNotFoundError:
        return CmdResult(127, "", f"not found: {args[0]}")  # same code as a shell
    return CmdResult(p.returncode, p.stdout, p.stderr)


def run_c_locale(args: list[str], timeout: float = 20.0) -> CmdResult:
    return run_cmd(args, timeout, env={"LC_ALL": "C.UTF-8"})
