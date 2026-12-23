# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for the failure report of the port probe tests (issue #636)."""

from __future__ import annotations

import socket
import subprocess

import pytest

from tests.unit.shared import _port_report


def test_report_names_the_refused_bind_and_the_wait(mocker):
    """Issue #636: a held port gives the errno name per bind and "still busy"."""
    mocker.patch.object(_port_report.shutil, "which", return_value=None)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("0.0.0.0", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        report = _port_report.port_report(port, deadline=0)

    line = next(line for line in report.splitlines() if "bind 0.0.0.0:" in line)
    assert "EADDRINUSE" in line or "EACCES" in line  # WSA-prefixed on Windows
    assert "port_is_free: still busy" in report


@pytest.mark.parametrize("found, run, expected", [
    pytest.param(None, None, "not installed", id="missing"),
    pytest.param("lsof", OSError("boom"), "failed: boom", id="cannot-start"),
    pytest.param("lsof", subprocess.TimeoutExpired("lsof", 2), "failed:", id="timeout"),
    pytest.param("lsof", subprocess.CompletedProcess([], 1, "", ""), "nothing listed (exit 1)", id="empty"),
    pytest.param("lsof", subprocess.CompletedProcess([], 0, "python 42 x\n", ""), "python 42 x", id="holder"),
])
def test_lsof_outcomes_are_reported_never_raised(mocker, found, run, expected):
    """Issue #636: a missing, failing or empty lsof is said so in the report."""
    mocker.patch.object(_port_report.shutil, "which", return_value=found)
    mocker.patch.object(_port_report.subprocess, "run", side_effect=[run])

    assert expected in _port_report._holders(12345, "posix")


def test_a_short_busy_state_is_timed_and_needs_no_lsof(mocker):
    """Issue #636: a port that comes free at once is timed before lsof could slow the answer."""
    mocker.patch.object(_port_report.port_probe, "port_is_free", side_effect=[False, True])
    holders = mocker.patch.object(_port_report, "_holders")

    assert "port_is_free: free when asked" in _port_report.port_report(12345)
    holders.assert_not_called()
