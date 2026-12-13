# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
When the worker watch started (worker management WM-AL-2).

Kept apart from the watch so ``views.stuck_jobs`` can read it without a
circular import.  A manager restart must mark nobody offline and requeue
nothing: staleness is measured from ``max(last_seen, started_at)`` while the
watch runs; when it has not started (switch off, pytest) ``last_seen`` alone.
"""

import threading

_lock = threading.Lock()
_state = {'started_at': None}


def watch_started_at():
    """Return when the watch started in this process, ``None`` when it has not."""
    with _lock:
        return _state['started_at']


def mark_started(at):
    """Record the start time of the watch."""
    with _lock:
        _state['started_at'] = at


def clear():
    """Forget the start time (the watch stopped; tests)."""
    mark_started(None)
