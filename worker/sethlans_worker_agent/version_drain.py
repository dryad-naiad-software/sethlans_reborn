# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Makes room once for the install of a required Blender version on a busy worker (#777).

Installs run only while no job does. With several slots and overlapping jobs that moment may never come, so
once an install is due (``blender_wait.install_is_due``) the main loop claims no job of either renderer until the
running ones have ended. The idle pass then installs as ever (``version_sync``), looks at the graphics cards,
and ``finish`` ends the drain. Nothing is stopped or handed back, and heartbeats go on.

``holds_claims`` is asked only while a job runs, a slot is free and nothing else keeps the worker from claiming, so
a worker with one slot never drains. A drain lasts at most ``MAX_DRAIN_SECONDS``, so a render that hangs on one
card does not idle the others without end. A version whose drain did not end in an install is remembered until the
worker restarts and causes no second one; it is still tried whenever no job runs.

All state belongs to the main loop thread; no locks.
"""
import logging
import time
from typing import Set

from sethlans_worker_agent import blender_wait, version_sync
from sethlans_worker_agent.tool_manager import tool_manager_instance

logger = logging.getLogger(__name__)

MAX_DRAIN_SECONDS = 3600.0
_clock = time.monotonic  # injectable (tests)

_draining: Set[str] = set()  # the versions the running drain is for; empty: no drain
_began = 0.0  # clock time the running drain began
_tried: Set[str] = set()  # drained for once without an install


def _due_versions(stop) -> Set[str]:
    """The queued versions to make room for. After an ask without a usable answer, which can take 20 s, no other
    version is asked about in this pass; none is once ``stop`` is set."""
    due, may_ask = set(), True
    for version in version_sync.pending_versions():
        if version in _draining:
            due.add(version)
        elif may_ask and version not in _tried and not stop.is_set():
            answer = blender_wait.install_is_due(version)
            may_ask = answer is not None
            if answer:
                due.add(version)
    return due


def holds_claims(stop) -> bool:
    """True while no job may be claimed, so a due install gets its idle moment; starts the drain.

    ``stop`` is the shutdown event; once set, no job is claimed either (#247).
    """
    global _draining, _began
    if _draining and _clock() - _began >= MAX_DRAIN_SECONDS:
        logger.warning("The running jobs did not end within an hour, so Blender %s is not installed yet. Taking jobs "
                       "again; the install is tried when no job runs.", ', '.join(sorted(_draining)))
        _tried.update(_draining)
        _draining = set()
        return False
    due = _due_versions(stop)
    if due and not _draining:
        _began = _clock()
        logger.info("Blender %s has to be installed, which needs a moment without jobs: this worker takes no new "
                    "jobs until the running ones have ended.", ', '.join(sorted(due)))
    elif _draining and not due:
        logger.info("Blender %s is no longer required: taking jobs again.", ', '.join(sorted(_draining)))
    _draining = due
    return bool(due) or stop.is_set()


def finish() -> None:
    """End the drain, if one runs. Called in a pass with no running job, after its installs were tried."""
    global _draining
    if not _draining:
        return
    missing = _draining - {blender['version'] for blender in tool_manager_instance.scan_for_local_blenders()}
    _tried.update(missing)
    if missing:
        logger.warning("Blender %s could not be installed. Taking jobs again; the install is tried again when no "
                       "job runs.", ', '.join(sorted(missing)))
    else:
        logger.info("Blender %s is installed. Taking jobs again.", ', '.join(sorted(_draining)))
    _draining = set()


def reset_for_tests() -> None:
    _draining.clear()
    _tried.clear()
