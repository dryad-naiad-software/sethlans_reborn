# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Quit Sethlans cascade sequencing (tray spec FR-21).

Order on ``target="all"``:

1. Worker: ask to stop + wait up to 30s.
2. Manager SIGTERM + wait 3s.
3. Tray SIGTERM + wait 2s.
4. Any survivors killed.
5. Launcher returns.

While Windows ends the session (issue #690) every wait also ends at the
session's deadline (``quit_state.not_after``), read again at each poll.
A worker that still runs then is not killed, and neither is anything
else: the rest is left to Windows.

A second quit click arriving during cascade escalates immediately to
killing all. How each child is asked and killed (the worker with its
process tree) is ``launcher.child_stop``.
"""

from __future__ import annotations

import logging
import subprocess
import time
from typing import Callable, Iterable, Optional

from launcher import child_stop, quit_state
from shared.stop_limits import MANAGER_GRACE_SECONDS, TRAY_GRACE_SECONDS, WORKER_GRACE_SECONDS

logger = logging.getLogger(__name__)

KILL_WAIT_SECONDS = 5.0


class _SecondQuitRequested(Exception):
    """Raised internally to abort the cascade when a 2nd quit arrives."""


def _wait_within_grace(
    proc: subprocess.Popen, grace: float,
    second_quit_check: Optional[Callable[[], bool]],
) -> bool:
    """Poll ``proc.wait`` until grace expires or second quit lands.

    Returns True if the process exited within grace, False otherwise.
    Raises ``_SecondQuitRequested`` if ``second_quit_check`` reports a
    second quit marker during the wait.
    """
    def check() -> None:
        if second_quit_check is not None and second_quit_check():
            raise _SecondQuitRequested()

    return child_stop.ended_within(proc, grace, after_poll=check)


def _force_kill(proc: subprocess.Popen, label: str) -> None:
    try:
        child_stop.kill(proc)
    except OSError as exc:
        logger.warning("kill() on %s failed: %s", label, exc)
    if not child_stop.ended_within(proc, KILL_WAIT_SECONDS):
        logger.error("%s failed to die after SIGKILL", label)


def ask(proc: Optional[subprocess.Popen], label: str) -> None:
    """Ask a running ``proc`` to stop, without waiting."""
    if proc is None or proc.poll() is not None:
        return
    logger.info("Asking %s (pid=%s) to stop", label, proc.pid)
    try:
        child_stop.request_stop(proc)
    except OSError as exc:
        logger.warning("The stop request to %s failed: %s", label, exc)


def _terminate_with_grace(
    proc: Optional[subprocess.Popen], label: str, grace: float,
    second_quit_check: Optional[Callable[[], bool]] = None, asked: bool = False,
) -> None:
    """Ask the process to stop (unless already ``asked``), then poll until exit or grace expiry.

    FR-21: while waiting, periodically invoke ``second_quit_check``.
    If it returns True, raise ``_SecondQuitRequested`` so the caller
    can escalate to ``emergency_kill_all`` immediately instead of
    finishing the graceful sequence.
    """
    if proc is None or proc.poll() is not None:
        return
    if not asked:
        ask(proc, label)
    started = time.monotonic()
    if _wait_within_grace(proc, grace, second_quit_check) or child_stop.leave_running(proc):
        return
    logger.warning(
        "%s did not exit within %.1fs; escalating to SIGKILL",
        label, time.monotonic() - started,
    )
    _force_kill(proc, label)


def _hard_kill(procs: Iterable[Optional[subprocess.Popen]]) -> None:
    for proc in procs:
        if proc is None or proc.poll() is not None:
            continue
        try:
            child_stop.kill(proc)
        except OSError as exc:
            logger.warning("kill() failed on pid=%s: %s",
                           proc.pid, exc)


def cascade_quit(
    worker: Optional[subprocess.Popen],
    manager: Optional[subprocess.Popen],
    tray: Optional[subprocess.Popen],
    second_quit_check: Optional[Callable[[], bool]] = None,
    worker_asked: bool = False,
) -> None:
    """Run the FR-21 cascade in order.

    ``worker_asked``: the worker was already asked to stop (:func:`ask`).
    If ``second_quit_check`` is provided and returns True mid-cascade,
    the remaining survivors are SIGKILLed immediately.
    """
    steps = (
        (worker, "worker", WORKER_GRACE_SECONDS, worker_asked),
        (manager, "manager", MANAGER_GRACE_SECONDS, False),
        (tray, "tray", TRAY_GRACE_SECONDS, False),
    )
    try:
        for proc, label, grace, asked in steps:
            if quit_state.left_to_windows():
                return
            _terminate_with_grace(proc, label, grace, second_quit_check, asked)
    except _SecondQuitRequested:
        logger.warning(
            "Second quit received during cascade; SIGKILLing survivors",
        )
        _hard_kill([worker, manager, tray])


def emergency_kill_all(
    worker: Optional[subprocess.Popen],
    manager: Optional[subprocess.Popen],
    tray: Optional[subprocess.Popen],
) -> None:
    """Second-click escalation: SIGKILL everything immediately."""
    logger.warning(
        "Emergency kill: second Quit received during cascade",
    )
    _hard_kill([worker, manager, tray])
