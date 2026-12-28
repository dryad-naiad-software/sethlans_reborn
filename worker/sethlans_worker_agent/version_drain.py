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
a worker with one slot never drains. A version whose drain did not end in an install is remembered until the
worker restarts and causes no second one; it is still tried whenever no job runs.

All state belongs to the main loop thread; no locks.
"""
import logging
from typing import Set

from sethlans_worker_agent import blender_wait, version_sync
from sethlans_worker_agent.tool_manager import tool_manager_instance

logger = logging.getLogger(__name__)

_draining: Set[str] = set()  # the versions the running drain is for; empty: no drain
_tried: Set[str] = set()  # drained for once without an install


def holds_claims() -> bool:
    """True while no job may be claimed, so a due install gets its idle moment; starts the drain."""
    global _draining
    due = {version for version in version_sync.pending_versions()
           if version in _draining or (version not in _tried and blender_wait.install_is_due(version))}
    if due and not _draining:
        logger.info("Blender %s has to be installed, which needs a moment without jobs: this worker takes no new "
                    "jobs until the running ones have ended.", ', '.join(sorted(due)))
    elif _draining and not due:
        logger.info("Blender %s is no longer required: taking jobs again.", ', '.join(sorted(_draining)))
    _draining = due
    return bool(due)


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
