# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Waiting for killed processes without ``psutil.wait_procs`` (issue #627): the clean-up
without a Job Object (``process_tree``) and the start-up sweep (``orphans``, on Windows too).

A finished process that nobody reaps stays a zombie, and ``wait_procs`` waits
on its bare PID until the timeout. A zombie with no other thread left holds
nothing, so it counts as gone. On Linux a zombie can still have a thread at
work (stuck in the graphics driver, for example): it stays a survivor.

The launched root is never waited on here: its exit status belongs to its
``Popen`` (``process_tree.reap``).
"""
import time
from typing import Callable, Iterable, List, Optional

import psutil

POLL_SECONDS = 0.1


def _no_thread_left(proc, macos: bool) -> bool:
    """For a zombie: macOS may refuse its thread count, and there it has no threads left."""
    try:
        return proc.num_threads() <= 1
    except psutil.ZombieProcess:
        return macos
    except psutil.NoSuchProcess:
        return True
    except (psutil.Error, OSError):
        return macos


def _exited(proc) -> bool:
    """True when it has an exit status; also reaps a child the worker adopted (PID 1 gets every orphan)."""
    try:
        return proc.wait(timeout=0) is not None
    except (psutil.Error, OSError):  # TimeoutExpired: still there
        return False


def is_gone(proc, root_pid: Optional[int] = None, macos: bool = psutil.MACOS) -> bool:
    """True once the process holds nothing any more; anything unreadable is a doubt (False)."""
    try:
        if not proc.is_running():  # gone, or the PID is another process's now: never wait on that one
            return True
        if proc.pid != root_pid and _exited(proc):
            return True
        return proc.status() == psutil.STATUS_ZOMBIE and _no_thread_left(proc, macos)
    except psutil.NoSuchProcess:
        return True
    except (psutil.Error, OSError):
        return False


def wait_gone(procs: Iterable, timeout_s: float, root_pid: Optional[int] = None,
              clock: Callable[[], float] = time.monotonic,
              sleep: Callable[[float], None] = time.sleep) -> List:
    """Poll until every process is gone or ``timeout_s`` passed; return those still there."""
    alive = list(procs)
    deadline = clock() + timeout_s
    while True:
        alive = [proc for proc in alive if not is_gone(proc, root_pid)]
        if not alive or clock() >= deadline:
            return alive
        sleep(POLL_SECONDS)
