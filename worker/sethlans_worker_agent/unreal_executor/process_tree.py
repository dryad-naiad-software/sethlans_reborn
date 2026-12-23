# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Termination and exit confirmation of a UE process tree (Unreal foundation
FR-UE-11 "Termination", "Exit confirmation").

* Windows: ``TerminateJobObject`` kills the whole job at once (on Windows
  ``psutil.terminate()`` is already ``TerminateProcess``; there is no
  graceful phase). ``confirm_job_exit`` terminates, waits up to
  ``EXIT_WAIT_SECONDS`` for ``ActiveProcesses == 0`` and returns the
  survivors ``[(pid, exe)]``.
* Fallback (non-Windows): snapshot the tree, kill the **root first** (so
  UE cannot relaunch crashed ShaderCompileWorkers), then the descendants;
  a zenserver is spared **by exact image path**, never by a name prefix.
  ``confirm_fallback_exit`` also takes the members of the root's session
  (``process_session``), waits with ``process_wait`` (not on a target that
  is gone or whose PID was reused; a finished zombie is gone, issue #627)
  and re-enumerates once, afresh (issue #606).
* Both paths end with ``reap``: the launched ``Popen`` is waited at most
  ``REAP_WAIT_SECONDS``; not reaped means a survivor (issue #459).

This module does not import ``blender_yield.terminate_process_tree``
(implementation boundary, FR-UE-11).
"""
import logging
import subprocess
import time
from typing import Callable, Iterable, List, Optional, Tuple

import psutil

from sethlans_worker_agent.unreal_executor import winpath
from sethlans_worker_agent.unreal_executor.job_object import JobObjectError
from sethlans_worker_agent.unreal_executor.process_session import RootSession, with_members
from sethlans_worker_agent.unreal_executor.process_wait import wait_gone
from sethlans_worker_agent.unreal_executor.runner_types import EXIT_WAIT_SECONDS
from sethlans_worker_agent.utils.process_scan import fresh_processes

logger = logging.getLogger(__name__)

POLL_SECONDS = 0.1
REAP_WAIT_SECONDS = 10.0  # a process already out of the job count signals in milliseconds
Survivor = Tuple[int, str]


def describe(procs: Iterable) -> Tuple[Survivor, ...]:
    out = []
    for proc in procs:
        try:
            exe = proc.exe() or proc.name()
        except (psutil.Error, OSError):
            exe = '?'
        out.append((int(proc.pid), exe))
    return tuple(sorted(out))


def _excluded(proc, excluded_images: frozenset) -> bool:
    try:
        return winpath.normcase(proc.exe() or '') in {winpath.normcase(path) for path in excluded_images}
    except (psutil.Error, OSError):
        return False


def snapshot_tree(root_pid: int, process_factory: Callable = psutil.Process) -> List:
    """Root first, then every descendant (empty when the root is gone)."""
    try:
        root = process_factory(root_pid)
        return [root] + list(root.children(recursive=True))
    except (psutil.Error, OSError):
        return []


def merged_snapshot(root, process_factory: Callable, earlier: List) -> List:
    """The tree as it is now, then what only the ``earlier`` snapshot holds (issue #625).

    A dead root that is not reaped (a zombie) still answers ``snapshot_tree`` while its former children
    have another parent, so the new snapshot alone would lose them. Duplicates are told by psutil's
    equality, (pid, create_time).
    """
    # Once reaped, the root's PID may be another process's: only the earlier snapshot is ours then.
    current = snapshot_tree(root.pid, process_factory) if root.poll() is None else []
    return current + [proc for proc in earlier if proc not in current]


def kill_tree_fallback(snapshot: List, excluded_images: frozenset) -> List:
    """Kill the root first, then the descendants; zenserver by exact image path is spared.

    Returns the processes to wait on: not the spared ones, and not those that are gone or whose PID now
    belongs to another process (waiting on the bare PID would wait on that one, issue #606).
    """
    waiting = []
    for proc in snapshot:
        if _excluded(proc, excluded_images):
            continue
        try:
            proc.kill()
        except psutil.NoSuchProcess:
            continue
        except (psutil.Error, OSError):
            pass  # refused: it is still there
        waiting.append(proc)
    return waiting


def _children_of(snapshot: List, procs: Iterable) -> List:
    """Those of ``procs`` whose parent is still a process of the snapshot."""
    parents = {proc.pid: proc for proc in reversed(snapshot)}
    children = []
    for proc in procs:
        try:
            parent = parents.get(proc.ppid())
            if parent is not None and parent.is_running():  # its PID may be another process's now (issue #606)
                children.append(proc)
        except (psutil.Error, OSError):
            continue
    return children


def confirm_fallback_exit(snapshot: List, excluded_images: frozenset, timeout_s: float = EXIT_WAIT_SECONDS,
                          process_iter: Callable = fresh_processes, session: Optional[RootSession] = None,
                          root_pid: Optional[int] = None) -> Tuple[Survivor, ...]:
    """Kill, wait for the snapshot and the session, re-enumerate once; return the survivors.

    ``root_pid`` is the launched process: it is left for its ``Popen`` to reap.
    """
    snapshot = with_members(snapshot, session, process_iter)
    alive = wait_gone(kill_tree_fallback(snapshot, excluded_images), timeout_s, root_pid)
    procs = list(process_iter())
    late = with_members(_children_of(snapshot, procs), session, lambda: procs)
    late = [proc for proc in late if proc not in snapshot and not _excluded(proc, excluded_images)]
    late = kill_tree_fallback(late, excluded_images)
    return describe(alive + wait_gone(late, min(timeout_s, 5.0), root_pid))


def _terminate(job, log: bool = True) -> bool:
    """``TerminateJobObject``; False when it failed (logged only when ``log``)."""
    try:
        job.terminate()
    except JobObjectError as exc:
        if log:
            logger.error("TerminateJobObject failed: %s", exc)
        return False
    return True


def _wait_empty(job, timeout_s: float, clock: Callable[[], float], sleep: Callable[[float], None]) -> bool:
    """True once the job has no active process; False on timeout or a query failure.

    The job is terminated again on every poll, so a member that was being
    created while the first termination ran cannot outlive the wait.
    """
    deadline = clock() + timeout_s
    logged = False
    while True:
        if not _terminate(job, log=not logged):
            logged = True  # a persistent failure is logged once per wait, not every poll
        try:
            if job.active_processes() == 0:
                return True
        except JobObjectError as exc:
            logger.error("Could not read the Job Object's process count: %s", exc)
            return False
        if clock() >= deadline:
            return False
        sleep(POLL_SECONDS)


def _job_survivors(job, process_factory: Callable) -> Tuple[Survivor, ...]:
    try:
        pids = job.pids()
    except JobObjectError:
        return ((0, 'unknown (Job Object query failed)'),)
    procs = []
    for pid in pids:
        try:
            procs.append(process_factory(pid))
        except (psutil.Error, OSError):
            continue
    return describe(procs) or ((0, 'unknown (Job Object still active)'),)


def confirm_job_exit(job, timeout_s: float = EXIT_WAIT_SECONDS, clock: Callable[[], float] = time.monotonic,
                     sleep: Callable[[float], None] = time.sleep,
                     process_factory: Callable = psutil.Process) -> Tuple[Survivor, ...]:
    """Terminate the job, wait for ``ActiveProcesses == 0``; the survivors (fail closed)."""
    if _wait_empty(job, timeout_s, clock, sleep):
        return ()
    return _job_survivors(job, process_factory)


def reap(proc, timeout_s: float) -> Tuple[Survivor, ...]:
    """Wait on the launched ``Popen`` once the tree is confirmed gone (FR-UE-11, issue #459).

    Windows drops a process from the job's active count as it starts to exit,
    before its process object is signalled, so ``poll()`` can still be ``None``
    after the job reads empty; a killed POSIX child stays a zombie until waited.
    """
    survivor = ((int(proc.pid), 'not reaped'),)
    try:
        proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return survivor
    except OSError:
        logger.exception("Waiting for the launched process %s failed", proc.pid)
        return survivor
    return ()
