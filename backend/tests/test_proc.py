from __future__ import annotations

import sys

from stockticker.proc import CmdResult, run_cmd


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
