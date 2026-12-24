# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.session_end` (issue #690), with a fake Win32 API; no real window."""

from __future__ import annotations

import logging
import sys
import threading
from types import SimpleNamespace

import pytest

import shared
from launcher import quit_state, session_end
from launcher.session_end import start as real_start  # the conftest replaces the module's own
from shared import hidden_window

CLOSEAPP, CRITICAL, LOGOFF = 0x1, 0x40000000, 0x80000000
HWND = 77


@pytest.fixture
def api(mocker):
    fake = SimpleNamespace(WNDPROC=lambda function: function, user32=mocker.Mock(), kernel32=mocker.Mock())
    fake.user32.DefWindowProcW.return_value = 5
    return fake


@pytest.fixture
def hold(mocker):
    """The wait inside WM_ENDSESSION; notes whether the quit was already requested when it began."""
    event = mocker.patch.object(session_end, "_hold", spec=threading.Event())
    event.wait.side_effect = lambda seconds: event.seen.append((quit_state.session_ending(), seconds))
    event.seen = []
    return event


def test_the_query_is_answered_yes_and_stops_nothing(api, hold):
    """#690: another program can still stop the sign-out."""
    assert session_end.make_wnd_proc(api)(HWND, session_end.WM_QUERYENDSESSION, 0, LOGOFF) == 1

    assert not quit_state.quit_requested() and hold.seen == []


@pytest.mark.parametrize("lparam, reason", [
    (0, "Windows is shutting down or restarting"),
    (CRITICAL, "Windows is shutting down or restarting"),
    (LOGOFF | CRITICAL, "Windows is signing out"),
    (LOGOFF - (1 << 32), "Windows is signing out"),  # as a signed 32-bit value
    (CLOSEAPP | LOGOFF, "Windows asks Sethlans to close"),
])
def test_the_end_requests_the_quit_says_why_and_holds_the_answer(api, hold, caplog, lparam, reason):
    """#690: the request with its deadline comes first; the answer waits until that deadline."""
    caplog.set_level(logging.INFO, logger=session_end.__name__)

    assert session_end.make_wnd_proc(api)(HWND, session_end.WM_ENDSESSION, 1, lparam) == 0

    assert quit_state.quit_target() == quit_state.QUIT_ALL
    [(requested, seconds)] = hold.seen
    assert requested and 0 < seconds <= session_end.SESSION_END_SECONDS
    assert reason in caplog.text


def test_a_cancelled_end_changes_nothing(api, hold):
    """#690: WM_ENDSESSION with FALSE means another program stopped it."""
    assert session_end.make_wnd_proc(api)(HWND, session_end.WM_ENDSESSION, 0, LOGOFF) == 0

    assert not quit_state.quit_requested() and hold.seen == []


def test_close_is_an_ordinary_quit_and_keeps_the_window(api):
    """#690: WM_CLOSE is Quit Sethlans with its normal graces; Windows' default would destroy the window."""
    assert session_end.make_wnd_proc(api)(HWND, hidden_window.WM_CLOSE, 0, 0) == 0

    assert quit_state.quit_target() == quit_state.QUIT_ALL and not quit_state.session_ending()
    api.user32.DefWindowProcW.assert_not_called()


def test_every_other_message_goes_to_windows(api):
    """#690: the window behaves like any other for what it does not handle."""
    assert session_end.make_wnd_proc(api)(HWND, 0x0081, 2, 3) == 5
    api.user32.DefWindowProcW.assert_called_once_with(HWND, 0x0081, 2, 3)


@pytest.mark.parametrize("msg, answer", [(session_end.WM_QUERYENDSESSION, 1), (session_end.WM_ENDSESSION, 0)])
def test_an_error_never_reaches_windows(api, mocker, caplog, msg, answer):
    """#690: a failing handler is logged, and still never keeps the session from ending."""
    mocker.patch.object(session_end, "_handle", side_effect=RuntimeError("boom"))

    assert session_end.make_wnd_proc(api)(HWND, msg, 1, 0) == answer

    assert "boom" in caplog.text


def test_a_failing_log_loses_neither_the_request_nor_the_hold(api, hold, mocker):
    """#690: the log file may be gone at that moment."""
    mocker.patch.object(session_end, "logger").info.side_effect = OSError("disk")

    assert session_end.make_wnd_proc(api)(HWND, session_end.WM_ENDSESSION, 1, 0) == 0

    assert quit_state.session_ending() and len(hold.seen) == 1


@pytest.mark.parametrize("platform, started", [("win32", 1), ("linux", 0), ("darwin", 0)])
def test_it_watches_once_and_only_on_windows(monkeypatch, mocker, platform, started):
    """#690: a second start in the same process does nothing; other systems have no such message."""
    monkeypatch.setattr(session_end, "_started", False)
    monkeypatch.setattr(session_end, "sys", SimpleNamespace(platform=platform))
    thread = mocker.patch.object(session_end, "threading").Thread

    real_start()
    real_start()

    assert thread.call_count == started


@pytest.fixture
def bindings(api, monkeypatch, mocker):
    monkeypatch.setattr(shared, "win32_api", api, raising=False)
    monkeypatch.setitem(sys.modules, "shared.win32_api", api)
    return mocker.patch.object(session_end.hidden_window, "run")


@pytest.mark.parametrize("failure", [OSError("no window"), None], ids=["cannot-be-made", "its-loop-ended"])
def test_without_its_window_there_is_one_warning(bindings, caplog, failure):
    """#690: Sethlans goes on as before, and the log says what is missing."""
    bindings.side_effect = failure

    session_end._watch()

    assert [r.levelname for r in caplog.records] == ["WARNING"]
    assert session_end.NOT_WATCHED in caplog.text


def test_the_window_is_made_also_when_the_shutdown_level_is_refused(api, bindings, caplog):
    """#690: the level is asked for before the window exists; without it the rest still works."""
    api.kernel32.SetProcessShutdownParameters.return_value = 0

    session_end._watch()

    api.kernel32.SetProcessShutdownParameters.assert_called_once_with(0x380, 1)
    bindings.assert_called_once()
    assert "refused the launcher's shutdown level" in caplog.text
