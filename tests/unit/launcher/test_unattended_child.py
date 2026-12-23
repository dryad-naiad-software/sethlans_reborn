# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.unattended_child` (FR-UA-5, FR-LN-7; 8c review items 3, 4, 7)."""

from __future__ import annotations

import signal
import subprocess
from pathlib import Path

import pytest

from launcher import loop_decisions as ld
from launcher import unattended_child as uc

SAVED = b'{"ok": true, "mode": "manager", "errors": []}\n'
LOGS = Path("logs")


class _Child:
    """A ``run_manager --setup --answers`` child; ``runs`` keeps it going until it is killed."""

    pid = 4321

    def __init__(self, stdout=SAVED, code=0, runs=False, on_wait=None):
        self.stdout, self.returncode, self.runs, self.on_wait = stdout, code, runs, on_wait
        self.killed = False

    def communicate(self, timeout=None):
        if self.on_wait is not None:
            self.on_wait()
        if self.runs and not self.killed:
            raise subprocess.TimeoutExpired("x", timeout)
        return self.stdout, None

    def kill(self):
        self.killed = True


@pytest.fixture
def start(mocker):
    return mocker.patch.object(uc.components, "start_unattended_setup", return_value=_Child())


def test_the_child_gets_the_setup_env_and_its_start_log(start, tmp_path):
    """FR-UA-5, FR-LN-7: the SETHLANS_SETUP_* values go to this child, its stderr to
    logs/unattended-start.log; a saved setup is the unattended setup kind."""
    outcome = uc.run_child(tmp_path / "a.ini", {"SETHLANS_SETUP_ADMIN_PASSWORD": "x"}, tmp_path / "logs")

    start.assert_called_once_with(tmp_path / "a.ini", {"SETHLANS_SETUP_ADMIN_PASSWORD": "x"},
                                  tmp_path / "logs" / "unattended-start.log")
    assert (outcome.code, outcome.result, outcome.setup_kind) == (
        0, {"ok": True, "mode": "manager", "errors": []}, ld.SETUP_UNATTENDED)


@pytest.mark.parametrize("stdout, code, expected_code, result", [
    pytest.param(b'{"ok": true, "mode": "worker", "errors": [], "skipped": "done"}\n', 0, 0,
                 {"ok": True, "mode": "worker", "errors": [], "skipped": "done"}, id="skipped"),
    pytest.param(b'{"ok": true, "mode": "worker", "errors": [], "skipped": null}\n', 0, 0,
                 {"ok": True, "mode": "worker", "errors": []}, id="null-skipped-not-copied"),
    pytest.param(b'{"ok": false, "mode": null, "errors": ["bad mode"]}\n', 1, 1, None, id="invalid"),
    pytest.param(b'noise\n{"ok": false, "mode": null, "errors": ["x"]}\n', 2, 2, None, id="failure-last-line"),
    pytest.param(SAVED, 1, 2, None, id="ok-with-nonzero-code"),
    pytest.param(b"Traceback\n", 1, 2, None, id="no-result-line"),
    pytest.param(SAVED, 3, 2, None, id="unknown-code"),
])
def test_the_result_line_and_the_code(stdout, code, expected_code, result):
    """FR-UA-5, decision 2026-11-29 b: 0/1/2 pass through with their line; a skip is no setup
    (a normal start follows); a missing or inconsistent line is exit 2."""
    outcome = uc.parse_child(stdout, code, LOGS / uc.START_LOG)

    assert outcome.code == expected_code
    if result is not None:
        assert outcome.result == result
        assert outcome.setup_kind == (None if "skipped" in result else ld.SETUP_UNATTENDED)


def test_no_result_line_names_the_start_log_reason(tmp_path):
    """FR-UA-5, #359: a child with no result line is reported by its reason file."""
    uc.components.reason_path(tmp_path / uc.START_LOG).write_bytes(b'{"reason": "settings folder is not owned"}')

    outcome = uc.parse_child(b"", 2, tmp_path / uc.START_LOG)

    assert outcome.result["errors"][0].startswith("settings folder is not owned; see ")


@pytest.mark.parametrize("ended_first, expected", [(False, 2), (True, 0)], ids=["stopped", "ended-just-before"])
def test_two_ctrl_c_stop_the_child_tree_and_nothing_escapes(start, mocker, tmp_path, ended_first, expected):
    """8c review items 3, 4: SIGINT during the run (twice) only asks for a stop: the child and
    everything under it are killed, no KeyboardInterrupt escapes; a child that ended with a
    valid result just before the kill is reported by that result."""
    proc = _Child(runs=True, on_wait=lambda: (signal.raise_signal(signal.SIGINT), signal.raise_signal(signal.SIGINT)))
    proc.stdout, proc.returncode = (SAVED, 0) if ended_first else (b"", 1)
    start.return_value = proc
    before = signal.getsignal(signal.SIGINT)
    kill = mocker.patch.object(uc, "kill_tree", side_effect=lambda child: setattr(child, "killed", True))

    outcome = uc.run_child(tmp_path / "a.ini", {}, tmp_path)

    kill.assert_called_once_with(proc)
    assert outcome.code == expected
    assert signal.getsignal(signal.SIGINT) is before  # restored


def test_no_end_within_the_limit_is_stopped(start, mocker, tmp_path):
    """FR-UA-5, item 7: a child that does not end within RUN_TIMEOUT_SECONDS is stopped (exit 2)."""
    start.return_value = _Child(runs=True, code=1, stdout=b"")
    mocker.patch.object(uc, "kill_tree", side_effect=lambda child: setattr(child, "killed", True))
    times = iter([0.0, uc.RUN_TIMEOUT_SECONDS])

    outcome = uc.run_child(tmp_path / "a.ini", {}, tmp_path, clock=lambda: next(times))

    assert outcome.code == 2 and "did not finish within 240 s" in outcome.result["errors"][0]


def test_kill_tree_kills_the_child_and_every_process_under_it(mocker):
    """8c review item 3: the worker command the child started is killed too, by PID."""
    below = [mocker.Mock(pid=pid) for pid in (2, 3)]
    for child in below:
        child.create_time.return_value = 2.0
        child.children.return_value = []
    process = mocker.patch("psutil.Process")
    process.return_value.create_time.return_value = 1.0
    process.return_value.children.return_value = below
    proc = _Child()

    uc.kill_tree(proc)

    process.assert_called_once_with(proc.pid)
    process.return_value.children.assert_called_once_with()
    assert proc.killed and all(child.kill.called for child in below)
