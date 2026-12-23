# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
How Caddy is asked to stop on Windows, and the kill behind it (issue #358).

The Win32 calls are replaced, so these run on every system. The real thing is
``tests/integration/shared/test_caddy_stop_windows.py``.
"""
import signal
import subprocess
from unittest.mock import MagicMock, call

import pytest

from shared.caddy_supervisor import CaddySupervisor, process, win_console

PID = 4711
CTRL_BREAK = 1
STDIN, STDOUT, STDERR = 0xFFFFFFF6, 0xFFFFFFF5, 0xFFFFFFF4


@pytest.fixture
def kernel32(monkeypatch):
    """A kernel32 for a process without a console, whose standard handles are empty."""
    dll = MagicMock()
    dll.GetConsoleCP.return_value = 0
    dll.GetStdHandle.return_value = None
    dll.AttachConsole.return_value = 1
    monkeypatch.setattr(win_console, "_kernel32", lambda: dll)
    monkeypatch.setattr(win_console, "_last_error", lambda: OSError("refused"))
    return dll


@pytest.fixture
def running(monkeypatch, tmp_path, kernel32):
    """``(supervisor, caddy)``: a supervisor on Windows whose Caddy ends only when a test says so."""
    monkeypatch.setattr(process.platform, "system", lambda: "Windows")
    monkeypatch.setattr(signal, "CTRL_BREAK_EVENT", CTRL_BREAK, raising=False)
    caddy = MagicMock(pid=PID)
    caddy.poll.return_value = None
    caddy.wait.side_effect = lambda timeout: _wait(caddy, timeout)
    caddy.kill.side_effect = lambda: caddy.poll.configure_mock(return_value=1)
    supervisor = CaddySupervisor(
        binary_path="caddy", caddyfile_path=tmp_path / "Caddyfile", caddyfile_renderer=str,
        template_kwargs={}, caddyfile_path_env="UNUSED", env_overlay_mapping={})
    supervisor._process = caddy
    return supervisor, caddy


def _wait(caddy, timeout):
    if caddy.poll() is None:
        raise subprocess.TimeoutExpired("caddy", timeout)
    return caddy.poll()


@pytest.mark.parametrize("code_page, flags", [(437, 0), (0, 0x08000000)])
def test_caddy_shares_the_supervisors_console_or_gets_a_hidden_one(kernel32, code_page, flags):
    """#358: only without a console of its own does the supervisor give Caddy a separate (hidden) one."""
    kernel32.GetConsoleCP.return_value = code_page
    with win_console.spawn_flags() as found:
        assert found == flags


def test_a_supervisor_with_a_console_stays_on_it(kernel32):
    """#358: a terminal is never left or joined; the block runs where it is."""
    kernel32.GetConsoleCP.return_value = 437
    with win_console.on_console_of(PID):
        kernel32.block()
    assert kernel32.mock_calls == [call.GetConsoleCP(), call.block()]


def test_a_supervisor_without_a_console_visits_caddys_and_leaves(kernel32):
    """#358: on Caddy's console only for the request, its standard handles kept, left also on an error."""
    with pytest.raises(ValueError), win_console.on_console_of(PID):
        kernel32.block()
        raise ValueError
    assert kernel32.mock_calls == [
        call.GetConsoleCP(), call.GetStdHandle(STDIN), call.GetStdHandle(STDOUT), call.GetStdHandle(STDERR),
        call.AttachConsole(PID),
        call.SetStdHandle(STDIN, None), call.SetStdHandle(STDOUT, None), call.SetStdHandle(STDERR, None),
        call.block(), call.FreeConsole()]


def test_stop_interrupts_caddy_and_does_not_kill_it(running, kernel32):
    """#358: a Caddy that honours the request ends without the kill; the request is made on its console."""
    supervisor, caddy = running

    def interrupted(sig):
        kernel32.AttachConsole.assert_called_once_with(PID)
        kernel32.FreeConsole.assert_not_called()
        caddy.poll.return_value = 0

    caddy.send_signal.side_effect = interrupted
    supervisor.stop(timeout=5.0)
    caddy.send_signal.assert_called_once_with(CTRL_BREAK)
    caddy.kill.assert_not_called()


def test_stop_kills_caddy_when_the_request_cannot_be_made(running, kernel32):
    """#358: a console that cannot be joined is not an error of the stop; the kill ends Caddy after the grace."""
    supervisor, caddy = running
    kernel32.AttachConsole.return_value = 0
    supervisor.stop(timeout=5.0)
    caddy.send_signal.assert_not_called()
    kernel32.FreeConsole.assert_not_called()
    assert caddy.wait.call_args_list[0] == call(timeout=5.0)
    caddy.kill.assert_called_once_with()
    assert not supervisor.is_running()
