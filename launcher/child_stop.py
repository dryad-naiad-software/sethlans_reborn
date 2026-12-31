# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
How the launcher stops a child, and what a kill takes with it (issue #250).

Every stop goes through :func:`request_stop` (ask) and, once the grace is
over, :func:`kill`.

* The worker (marked by :func:`mark_worker`): on Windows ``terminate()`` is a
  hard kill that skips the worker's shutdown, and no console event can reach
  it (the windowed launcher shares no console with it). So it is asked by
  creating its stop file, which the worker watches
  (``sethlans_worker_agent.stop_watch``). Elsewhere ``terminate()`` (SIGTERM)
  is the request. A kill of the worker takes its whole process tree, because
  Blender runs in its own process group and would survive its parent.
* When Windows ends the session and its time is up, a worker that still runs is
  left alone (:func:`leave_running`, issue #690): it may be handing its job
  back at that moment.
* A manager that was shut down in the web app stops by itself once it is let
  (``launcher.web_shutdown``, #887).
* Every other child: ``terminate()``, then ``kill()``. Their trees are left
  alone (the tray may have opened the user's own programs).
"""
from __future__ import annotations

import contextlib
import logging
import subprocess
import sys
from pathlib import Path
from typing import Callable, NamedTuple, Optional

from launcher import quit_state, web_shutdown
from shared import polled_wait
from shared.processes_below import processes_below

logger = logging.getLogger(__name__)

USE_STOP_FILE = sys.platform == "win32"
_MARK = "sethlans_worker"


class _Worker(NamedTuple):
    stop_file: Optional[Path]  # None: terminate() is the stop request


def mark_worker(proc: subprocess.Popen, stop_file: Optional[Path]) -> None:
    """Note that ``proc`` is the worker, asked to stop through ``stop_file`` when given."""
    setattr(proc, _MARK, _Worker(stop_file))


def _worker(proc) -> Optional[_Worker]:
    mark = getattr(proc, _MARK, None)
    return mark if isinstance(mark, _Worker) else None


def request_stop(proc: subprocess.Popen) -> None:
    """Ask ``proc`` to end; ``OSError`` when the request could not be made."""
    mark = _worker(proc)
    if mark is not None and mark.stop_file is not None:
        mark.stop_file.touch()
    elif not web_shutdown.let_stop(proc):
        proc.terminate()


def ended_within(proc: subprocess.Popen, seconds: float, after_poll: Optional[Callable[[], None]] = None) -> bool:
    """Whether ``proc`` ends within ``seconds``, or within what a session that is ending leaves (#690)."""
    return polled_wait.process_ended(proc, seconds, quit_state.not_after, after_poll)


def leave_running(proc: subprocess.Popen) -> bool:
    """True, with one log line, when ``proc`` is the worker, still running with the session's time up (#690)."""
    if _worker(proc) is None or not quit_state.session_time_up() or proc.poll() is not None:
        return False
    quit_state.leave_to_windows()
    logger.warning("The worker (pid %s) has not stopped yet and Windows is ending the session; it is not killed",
                   proc.pid)
    return True


def kill(proc: subprocess.Popen) -> None:
    """Kill ``proc``; for the worker, every process under it too."""
    if _worker(proc) is None:
        proc.kill()
    else:
        kill_tree(proc)


def kill_tree(proc: subprocess.Popen) -> None:
    """Kill ``proc`` and every process under it, by PID (listed before anything is killed).

    ``proc`` is suspended first, so it starts nothing between the listing and the kill.
    """
    import psutil

    below = []
    try:
        parent = psutil.Process(proc.pid)
        with contextlib.suppress(psutil.NoSuchProcess, psutil.AccessDenied):
            parent.suspend()
        below = processes_below(parent)
    except psutil.Error:
        pass
    try:
        proc.kill()
    except OSError as exc:
        logger.warning("Could not kill pid %s: %s", proc.pid, exc)
    for child in below:
        try:
            child.kill()
        except psutil.NoSuchProcess:
            pass
        except psutil.Error as exc:
            logger.warning("Could not kill pid %s under pid %s: %s", child.pid, proc.pid, exc)
