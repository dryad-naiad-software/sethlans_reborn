# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The launcher's process-wide quit request (issue #163, FR-21).

A quit has a target: ``"all"`` (Quit Sethlans, a signal) or
``"manager"`` (Quit Manager). The rules:

* the target and the event change together under one lock, so no reader
  ever sees the event set with no target;
* ``"all"`` is never downgraded to ``"manager"``;
* :func:`clear_manager_quit` clears only a pending ``"manager"`` request
  (compare-and-clear), so a Quit Sethlans or a signal that arrives while
  the manager is being stopped is not lost;
* the end of the Windows session (:func:`request_session_end`, issue #690)
  is an ``"all"`` with a deadline, set together with the target and never
  cleared; :func:`not_after` cuts every wait of the stop to it;
* the signal handler (:func:`signal_quit`) takes no lock and logs
  nothing: it sets a plain flag, which :func:`quit_target` reports as
  ``"all"``. Waits (:func:`wait_or_quit`) notice it within their timeout.

``launcher.supervision`` re-exports the ones the loop and the tray use.
"""
from __future__ import annotations

import threading
import time
from typing import Optional

QUIT_ALL = "all"
QUIT_MANAGER = "manager"
SESSION_MARGIN_SECONDS = 0.2  # the launcher is done this long before the session's deadline

_lock = threading.Lock()
_event = threading.Event()
_target: Optional[str] = None
_signalled = False  # set by the signal handler only; read without a lock
_session_deadline: Optional[float] = None  # time.monotonic; set once Windows ends the session
_left_to_windows = False  # the time is up and the worker still runs: nothing more is killed


def request_quit(target: str = QUIT_ALL) -> None:
    """Ask the loop to quit ``target``; a pending ``"all"`` stays ``"all"``."""
    global _target
    with _lock:
        if _target != QUIT_ALL:
            _target = target
        _event.set()


def request_session_end(deadline: float) -> None:
    """Windows ends the session: a full quit that must be over by ``deadline`` (the first one stands)."""
    global _target, _session_deadline
    with _lock:
        if _session_deadline is None:
            _session_deadline = deadline
        _target = QUIT_ALL
        _event.set()


def session_ending() -> bool:
    with _lock:
        return _session_deadline is not None


def not_after(deadline: float) -> float:
    """``deadline``, or the end of the session's time when that comes first."""
    with _lock:
        if _session_deadline is None:
            return deadline
        return min(deadline, _session_deadline - SESSION_MARGIN_SECONDS)


def session_time_up() -> bool:
    """Whether the session is ending and the time for stopping is over."""
    with _lock:
        return _session_deadline is not None and time.monotonic() >= _session_deadline - SESSION_MARGIN_SECONDS


def leave_to_windows() -> None:
    """From now on the launcher kills nothing more; Windows ends what still runs."""
    global _left_to_windows
    with _lock:
        _left_to_windows = True


def left_to_windows() -> bool:
    with _lock:
        return _left_to_windows


def signal_quit() -> None:
    """For the signal handler: no lock, no logging, one assignment."""
    global _signalled
    _signalled = True


def was_signalled() -> bool:
    return _signalled


def quit_target() -> Optional[str]:
    """``"all"`` after a signal, else the pending target, else ``None``."""
    if _signalled:
        return QUIT_ALL
    with _lock:
        return _target


def quit_requested() -> bool:
    return quit_target() is not None


def clear_manager_quit() -> bool:
    """Clear a pending ``"manager"`` quit (it was handled); True when cleared.

    A pending ``"all"`` or a signal is never cleared.
    """
    global _target
    with _lock:
        if _signalled or _target != QUIT_MANAGER:
            return False
        _target = None
        _event.clear()
        return True


def wait_or_quit(timeout: float) -> bool:
    """Wait up to ``timeout`` seconds; True as soon as a quit is requested."""
    if _signalled:
        return True
    return _event.wait(timeout=timeout) or _signalled


def get_event() -> threading.Event:
    """The event a tray quit sets (a signal sets only the flag)."""
    return _event


def reset_for_tests() -> None:
    global _target, _signalled, _session_deadline, _left_to_windows
    with _lock:
        _target = _session_deadline = None
        _left_to_windows = False
        _signalled = False
        _event.clear()
