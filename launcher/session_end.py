# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Noticing that Windows ends the session: sign-out, restart, shutdown (issue #690).

Windows tells only programs with a top-level window. So :func:`start` makes
one, never shown, on a daemon thread of its own, and raises the launcher's
shutdown level: Windows then asks the launcher before the programs it
started (a child always starts at the default level) and shows no "this app
is preventing shutdown" screen for it.

* ``WM_QUERYENDSESSION`` (may the session end?) is answered yes at once.
  Nothing is stopped yet: another program can still stop the sign-out.
* ``WM_ENDSESSION`` (it ends) makes the quit request with its deadline
  (``quit_state.request_session_end``), logs why, and holds its answer until
  that deadline. Windows ends the launcher once it is answered, or after
  about 5 seconds; the loop stops everything meanwhile, and the launcher's
  own exit ends the hold earlier.
* ``WM_CLOSE`` (somebody asks this program to close) is Quit Sethlans.

An error in here never reaches Windows, and never keeps Sethlans from
starting: without the window it runs as it does on Linux and macOS, where
:func:`start` does nothing.
"""
from __future__ import annotations

import contextlib
import logging
import sys
import threading
import time

from launcher import quit_state
from shared import hidden_window

logger = logging.getLogger(__name__)

CLASS_NAME = "SethlansLauncherSessionEnd"
SESSION_END_SECONDS = 4.5  # Windows allows about 5 s after WM_ENDSESSION

WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
ENDSESSION_CLOSEAPP = 0x00000001
ENDSESSION_LOGOFF = 0x80000000
SHUTDOWN_LEVEL = 0x380  # a program's default is 0x280; the higher level is asked first
SHUTDOWN_NORETRY = 0x00000001

NOT_WATCHED = ("Sethlans is not told when Windows ends the session (sign-out, restart, shutdown), so it cannot "
               "stop in order then")

_start_lock = threading.Lock()
_started = False
_hold = threading.Event()  # never set, and used for nothing else: the wait inside WM_ENDSESSION


def start() -> None:
    """Watch for the end of the session from now on; nothing on other systems, and nothing the second time."""
    global _started
    if sys.platform != "win32":
        return
    with _start_lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_watch, name="session-end", daemon=True).start()


def _watch() -> None:
    """The thread: the shutdown level, then the window and its loop, which ends only with the launcher."""
    try:
        from shared import win32_api as api

        _raise_shutdown_level(api)
        callback = make_wnd_proc(api)  # this frame keeps it alive while the window exists
        hidden_window.run(api, CLASS_NAME, callback,
                          ex_style=hidden_window.WS_EX_NOACTIVATE | hidden_window.WS_EX_TOOLWINDOW)
    except Exception:  # noqa: BLE001 - Sethlans runs without it
        logger.warning(NOT_WATCHED, exc_info=True)
    else:
        logger.warning("%s: its window is gone", NOT_WATCHED)


def _raise_shutdown_level(api) -> None:
    if not api.kernel32.SetProcessShutdownParameters(SHUTDOWN_LEVEL, SHUTDOWN_NORETRY):
        logger.warning("Windows refused the launcher's shutdown level; its children may be ended before it")


def make_wnd_proc(api):
    """The window's ``WNDPROC``; the caller keeps it alive as long as the window."""
    def wnd_proc(hwnd, msg, wparam, lparam):
        try:
            return _handle(api, hwnd, msg, wparam, lparam)
        except Exception:  # noqa: BLE001 - never into Windows
            with contextlib.suppress(Exception):
                logger.exception("The session-end window failed on message 0x%04x", msg)
            return 1 if msg == WM_QUERYENDSESSION else 0

    return api.WNDPROC(wnd_proc)


def _handle(api, hwnd, msg, wparam, lparam) -> int:
    if msg == WM_QUERYENDSESSION:
        return 1
    if msg == WM_ENDSESSION:
        if wparam:
            _session_ends(lparam)
        else:
            logger.info("The end of the Windows session was cancelled; going on")
        return 0
    if msg == hidden_window.WM_CLOSE:
        quit_state.request_quit(quit_state.QUIT_ALL)
        logger.info("Windows or another program asked Sethlans to close; quitting")
        return 0
    if msg == hidden_window.WM_DESTROY:
        api.user32.PostQuitMessage(0)
        return 0
    return api.user32.DefWindowProcW(hwnd, msg, wparam, lparam)


def _session_ends(lparam: int) -> None:
    """The request first, then the log, then the hold: no lock is held and nothing logged during it."""
    deadline = time.monotonic() + SESSION_END_SECONDS
    quit_state.request_session_end(deadline)
    with contextlib.suppress(Exception):
        logger.info("%s; stopping within %.1f s", _reason(lparam), SESSION_END_SECONDS)
    _hold.wait(max(deadline - time.monotonic(), 0.0))


def _reason(lparam: int) -> str:
    """Why, from the bits of ``lParam`` (several can be set)."""
    if lparam & ENDSESSION_CLOSEAPP:
        return "Windows asks Sethlans to close"
    if lparam & ENDSESSION_LOGOFF:
        return "Windows is signing out"
    return "Windows is shutting down or restarting"
