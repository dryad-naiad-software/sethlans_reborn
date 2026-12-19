# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What to do when a component's process ended on its own (FR-CR-4, FR-CR-5, FR-CR-9).

:func:`decide` is pure: ``(component, exit code, earlier unexpected stop
times, now) -> Decision``. It reads no file, process or clock; the loop
passes ``time.monotonic()`` (or a test's clock) as ``now``. Only a process
the loop still tracked as running reaches it: a stop the launcher asked for
changes the component's state first and never comes here.

By exit code:

* worker 0 (on POSIX a SIGTERM, a session end or a plain ``kill``; the
  worker exits 0 only after a shutdown request, including its page's
  "shut down" action): ``STOPPED``, not restarted;
* worker 4 or 5, manager 11 or 13: ``NOT_RESTARTABLE``, a restart cannot
  help until the person changes something;
* manager 12 (no usable admin): ``NO_ADMIN``, the loop goes back to setup;
* anything else, including ``None`` (no code: it did not start, or it was
  stopped for not answering) and a Windows 1 from Task Manager: an
  unexpected stop.

An unexpected stop restarts after 5, 10, 20, then 40 s (the step is the
number of unexpected stops in the last ten minutes, this one included).
The fifth unexpected stop within 10 minutes is ``PAUSE``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

from shared.manager_exit_codes import EXIT_DATA_FOLDER, EXIT_FIRST_START_FAILED, EXIT_NO_ADMIN

MANAGER = "manager"
WORKER = "worker"
FRONT_DOOR = "front_door"

# The worker's exit codes: enrollment_start.ENROLL_FAILED and ui_password_env.UI_PASSWORD_FAILED
# (the launcher imports no worker code; a test keeps the numbers equal).
WORKER_ENROLL_FAILED = 4
WORKER_PASSWORD_FAILED = 5

BACKOFF_SECONDS = (5.0, 10.0, 20.0, 40.0)
WINDOW_SECONDS = 600.0
STOP_LIMIT = 5

RESTART = "restart"
PAUSE = "pause"
STOPPED = "stopped"
NOT_RESTARTABLE = "not_restartable"
NO_ADMIN = "no_admin"

LABELS = {MANAGER: "The manager", WORKER: "The worker", FRONT_DOOR: "The front door"}
_NOT_RESTARTABLE_CODES = {
    MANAGER: frozenset({EXIT_FIRST_START_FAILED, EXIT_DATA_FOLDER}),
    WORKER: frozenset({WORKER_ENROLL_FAILED, WORKER_PASSWORD_FAILED}),
}


@dataclass(frozen=True)
class Decision:
    """The answer of :func:`decide`.

    ``delay`` is the restart delay for ``RESTART``; ``stop_times`` is the
    unexpected-stop window to keep (``RESTART`` and ``PAUSE``: the old
    ones inside the window plus this one; the other kinds leave it as given).
    """

    kind: str
    delay: float = 0.0
    stop_times: tuple = ()


def paused_reason(component: str) -> str:
    return f"{LABELS[component]} kept stopping; restarts are paused"


def _unexpected(stop_times: Sequence[float], now: float) -> Decision:
    window = tuple(t for t in stop_times if now - t < WINDOW_SECONDS) + (now,)
    if len(window) >= STOP_LIMIT:
        return Decision(PAUSE, stop_times=window)
    return Decision(RESTART, delay=BACKOFF_SECONDS[len(window) - 1], stop_times=window)


def decide(component: str, exit_code: Optional[int], stop_times: Sequence[float], now: float) -> Decision:
    """The decision for ``component`` whose process ended with ``exit_code`` (module doc)."""
    if component == WORKER and exit_code == 0:
        return Decision(STOPPED, stop_times=tuple(stop_times))
    if component == MANAGER and exit_code == EXIT_NO_ADMIN:
        return Decision(NO_ADMIN, stop_times=tuple(stop_times))
    if exit_code in _NOT_RESTARTABLE_CODES.get(component, ()):
        return Decision(NOT_RESTARTABLE, stop_times=tuple(stop_times))
    return _unexpected(stop_times, now)
