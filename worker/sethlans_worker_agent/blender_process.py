# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The one way the worker starts Blender: a Blender must not outlive the worker (#610).

``popen`` and ``run`` are ``subprocess.Popen`` and ``subprocess.run`` with
that added; process groups and sessions stay the caller's choice.

* **Windows:** every Blender is put into one Job Object with
  ``KILL_ON_JOB_CLOSE`` (``shared.win_job``). Only the worker holds its
  handle and never closes it, so the kernel does when the worker ends,
  however it ends, and kills every member and its children. A worker that is
  already in a job (a launcher's, a CI runner's) nests them (Windows 8+).
* **Linux:** ``PR_SET_PDEATHSIG(SIGKILL)``. The kernel sends it when the
  *thread* that started the process ends, so **the calling thread must wait
  for Blender**: every caller does (job, benchmark and detection threads).
  It covers Blender itself, not processes Blender starts.
* **macOS:** it has neither mechanism. A guard process (``child_guard``)
  kills Blender and what is below it once the worker is gone.

Best effort: if the confinement cannot be set up, Blender still runs and the
log says it will not be ended with the worker.
"""
import logging
import os
import signal
import subprocess
import sys
import threading

from sethlans_worker_agent import child_guard
from shared import win_job

logger = logging.getLogger(__name__)

PLATFORM = sys.platform
_PR_SET_PDEATHSIG = 1  # linux/prctl.h
_NOT_CONFINED = "Blender will not be ended automatically if the worker dies."

_job_lock = threading.Lock()  # leaf lock
_job = None


def _load_prctl():
    """libc's ``prctl``, resolved here so the forked child only has to call it."""
    if PLATFORM != 'linux':
        return None
    try:
        import ctypes
        return ctypes.CDLL(None, use_errno=True).prctl
    except (OSError, AttributeError) as exc:
        logger.warning("prctl is not available (%s). %s", exc, _NOT_CONFINED)
        return None


_prctl = _load_prctl()


def _die_with_parent(parent_pid: int):
    """A ``preexec_fn``: runs in the forked child, so it must not log, lock or raise."""
    prctl = _prctl

    def preexec() -> None:
        prctl(_PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0)
        if os.getppid() != parent_pid:  # the worker died before prctl took effect
            os.kill(os.getpid(), signal.SIGKILL)

    return preexec


def _worker_job():
    """The worker's Job Object, created on first use; None (logged) if Windows refuses."""
    global _job
    with _job_lock:
        if _job is None:
            _job = win_job.create_job()
        return _job


def _confine_windows(process) -> None:
    # Assigned after the start: Blender starts no process of its own this early.
    if isinstance(getattr(process, '_handle', None), int):
        if win_job.assign_process(_worker_job(), process):
            return
    logger.warning("Blender (pid %s) is not in the worker's Job Object. %s", process.pid, _NOT_CONFINED)


def popen(command, **kwargs) -> subprocess.Popen:
    """``subprocess.Popen`` for Blender; the calling thread must wait for the process."""
    if PLATFORM == 'linux' and _prctl is not None:
        kwargs['preexec_fn'] = _die_with_parent(os.getpid())
    process = subprocess.Popen(command, **kwargs)
    if PLATFORM == 'win32':
        _confine_windows(process)
    child_guard.add(process)  # macOS only
    return process


def run(command, *, capture_output=False, timeout=None, check=False, **kwargs) -> subprocess.CompletedProcess:
    """``subprocess.run`` for Blender (the same results and exceptions, without ``input``)."""
    if capture_output:
        kwargs['stdout'] = kwargs['stderr'] = subprocess.PIPE
    with popen(command, **kwargs) as process:
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            process.kill()
            if PLATFORM == 'win32':  # POSIX already has what was read in the exception
                exc.stdout, exc.stderr = process.communicate()
            else:
                process.wait()
            raise
        except BaseException:
            process.kill()
            raise
        return_code = process.poll()
    if check and return_code:
        raise subprocess.CalledProcessError(return_code, process.args, output=stdout, stderr=stderr)
    return subprocess.CompletedProcess(process.args, return_code, stdout, stderr)
