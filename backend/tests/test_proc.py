from __future__ import annotations

import dataclasses
import os
import subprocess
import sys

from stockticker.app import Deps, create_app
from stockticker.clock import time_synced
from stockticker.proc import CmdResult, run_c_locale, run_cmd

PRINT_ENV = [sys.executable, "-c", "import os; print(os.environ.get('LC_ALL'), os.environ.get('STOCKTICKER_T'))"]


def test_exit_code_and_output():
    r = run_cmd([sys.executable, "-X", "utf8", "-c", "import sys; print('hej åäö'); sys.stderr.write('fel'); sys.exit(3)"])
    assert r == CmdResult(3, "hej åäö\n", "fel")


def test_timeout_returns_124():
    r = run_cmd([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.3)
    assert r.returncode == 124
    assert r.stderr == "timeout"


def test_missing_binary_returns_127():
    r = run_cmd(["definitely-not-a-binary-xyz"])
    assert r.returncode == 127


def test_env_is_merged_over_the_environment(monkeypatch):
    monkeypatch.setenv("LC_ALL", "sv_SE.UTF-8")
    monkeypatch.setenv("STOCKTICKER_T", "kept")
    assert run_cmd(PRINT_ENV, env={"LC_ALL": "C.UTF-8"}).stdout == "C.UTF-8 kept\n"
    assert run_cmd(PRINT_ENV).stdout == "sv_SE.UTF-8 kept\n"
    assert run_c_locale(PRINT_ENV).stdout == "C.UTF-8 kept\n"
    assert os.environ["LC_ALL"] == "sv_SE.UTF-8"


async def test_nmcli_and_timedatectl_run_with_a_fixed_locale(config, monkeypatch):
    seen: dict[str, str | None] = {}

    def record(args, **kwargs):
        seen[args[0]] = (kwargs.get("env") or {}).get("LC_ALL")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(subprocess, "run", record)
    real = create_app(dataclasses.replace(config, fake_hw=False), deps=Deps())
    real.state.wifi.status()
    await time_synced()
    assert seen == {"nmcli": "C.UTF-8", "timedatectl": "C.UTF-8"}
    seen.clear()
    await time_synced(Deps().run)  # what create_app hands to the clock
    assert seen == {"timedatectl": "C.UTF-8"}
