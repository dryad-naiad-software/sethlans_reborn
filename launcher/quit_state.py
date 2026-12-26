# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The launcher's process-wide quit request (issue #163, FR-21).

There is one kind of quit: everything stops (Quit Sethlans in the tray, a
signal, the end of the Windows session). Once asked for, it is never
taken back. The rules:

* the end of the Windows session (:func:`request_session_end`, issue #690)
  is a quit with a deadline. The deadline is set before the event, so
  whoever sees that quit sees its deadline too; :func:`not_after` cuts
  every wait of the stop to it;
* the signal handler (:func:`signal_quit`) takes no lock and logs
  nothing: it sets a plain flag, which :func:`quit_requested` reads
  too. Waits (:func:`wait_or_quit`) notice it within their timeout.

``launcher.supervision`` re-exports the ones the loop and the tray use.
"""
from __future__ import annotations

import threading
import time
from typing import Optional

SESSION_MARGIN_SECONDS = 0.2  # the launcher is done this long before the session's deadline

_lock = threading.Lock()  # guards the session's deadline and _left_to_windows
_event = threading.Event()  # set by every quit but a signal
_signalled = False  # set by the signal handler only; read without a lock
_session_deadline: Optional[float] = None  # time.monotonic; set once Windows ends the session
_left_to_windows = False  # the time is up and the worker still runs: nothing more is killed


def request_quit() -> None:
    """Ask the loop to stop everything and end."""
    _event.set()


def request_session_end(deadline: float) -> None:
    """Windows ends the session: a quit that must be over by ``deadline`` (the first one stands)."""
    global _session_deadline
    with _lock:
        if _session_deadline is None:
            _session_deadline = deadline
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


def quit_requested() -> bool:
    return _signalled or _event.is_set()


def wait_or_quit(timeout: float) -> bool:
    """Wait up to ``timeout`` seconds; True as soon as a quit is requested."""
    if _signalled:
        return True
    return _event.wait(timeout=timeout) or _signalled


def reset_for_tests() -> None:
    global _signalled, _session_deadline, _left_to_windows
    with _lock:
        _session_deadline = None
        _left_to_windows = False
        _signalled = False
        _event.clear()
