"""Run an external command and never raise: callers look at the return code.

Shared by the update, Wi-Fi and night-mode code. Always an argument list, never a shell.
Async callers wrap it: `await asyncio.to_thread(run_cmd, [...])`.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass


@dataclass(frozen=True)
class CmdResult:
    returncode: int
    stdout: str
    stderr: str


def run_cmd(args: list[str], timeout: float = 20.0) -> CmdResult:
    try:
        p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return CmdResult(124, "", "timeout")  # same code as coreutils `timeout`
    except FileNotFoundError:
        return CmdResult(127, "", f"not found: {args[0]}")  # same code as a shell
    return CmdResult(p.returncode, p.stdout, p.stderr)
