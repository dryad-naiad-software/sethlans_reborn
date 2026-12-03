# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene reader's child process, the operating-system side (Blender
scenes SC-RD-2).

* :func:`child_argv`: ``run_manager.py --read-scene`` from source, or the
  frozen manager executable with that flag (``shared.blend_reader.launch``).
* :func:`spawn`: stdin and stdout are pipes, stderr goes to ``DEVNULL``;
  the child gets only the environment the interpreter needs to start
  (:func:`child_env`), never the manager's secrets (security review M6).
* :func:`make_job` and :func:`assign_job`: on Windows a Job Object with a
  1 GiB process memory limit (``JOB_MEMORY_LIMIT``, the child's own check
  uses the same constant) and kill-on-close (``shared.win_job``) is made
  **before** the child starts; the child is started suspended
  (``CREATE_SUSPENDED``), put in the Job, and only then resumed and given
  input (security review M1, C23-6: from source the venv ``python.exe``
  launcher would otherwise start the real interpreter outside the Job); a
  child that cannot be put there is not used. On POSIX the child limits itself (``RLIMIT_AS``,
  ``oom_score_adj``) before it reads stdin. The resident-memory watch and
  the 120 s limit of the runner apply on every OS, so a macOS child that
  runs without ``RLIMIT_AS`` is still killed at 1 GiB.
* :func:`resident_bytes`: the resident memory of the child and its
  children (the psutil backstop, every platform). From source on Windows
  in a venv, ``python.exe`` is a launcher that starts the real
  interpreter as its child, so the whole tree counts.
* :func:`kill_tree`: kill the child and its children, ``psutil.wait_procs``
  with a 5 s timeout, then reap the child.

Only the process this module started, and its children, are ever killed.
"""
import logging
import os
import subprocess
import sys

import psutil

from shared.blend_reader.limits import JOB_MEMORY_LIMIT
from shared.frozen_paths import is_frozen

logger = logging.getLogger(__name__)

MEMORY_LIMIT = JOB_MEMORY_LIMIT
CREATE_SUSPENDED = 0x4  # Windows process creation flag (WinBase.h); not exported by ``subprocess``
REAP_SECONDS = 5.0

# What the interpreter needs to start; nothing else of the manager's environment.
WINDOWS_ENV = ('SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR', 'PATH', 'TEMP', 'TMP')
POSIX_ENV = ('PATH', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TMPDIR')
SOURCE_ENV = ('PYTHONPATH',)


def child_argv():
    """The child's command line, for source and frozen modes."""
    from shared.blend_reader import launch
    return list(launch.child_argv())


def child_env(environ=None):
    """The child's environment: only the names the interpreter needs (``PYTHONPATH`` from source)."""
    environ = os.environ if environ is None else environ
    names = WINDOWS_ENV if sys.platform == 'win32' else POSIX_ENV
    if not is_frozen():
        names += SOURCE_ENV
    return {name: environ[name] for name in names if name in environ}


def spawn(argv):
    """Start the child with piped stdin and stdout, no stderr and the minimal environment.

    On Windows it starts suspended; :func:`assign_job` resumes it once it is in the Job.
    """
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) | CREATE_SUSPENDED if sys.platform == 'win32' else 0
    return subprocess.Popen(  # nosec B603 - list form, the manager's own executable
        argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        close_fds=True, creationflags=flags, env=child_env(),
    )


def _not_limited(exc):
    logger.warning("The scene reader's memory limit could not be set: %s", exc.__class__.__name__)


def make_job():
    """``(job, ok)`` before the child starts: the Windows Job Object; ``(None, True)`` off Windows.

    ``ok`` is False when the job could not be made; no child is started then.
    """
    if sys.platform != 'win32':
        return None, True
    try:
        from shared import win_job
        job = win_job.create_job(process_memory_limit=MEMORY_LIMIT)
    except Exception as exc:  # noqa: BLE001 -- any failure means the child would not be limited
        _not_limited(exc)
        return None, False
    return job, job is not None


def assign_job(job, proc):
    """Put the suspended ``proc`` in ``job``, then resume it (Windows); True off Windows.

    False: the child is not limited (or not resumed); the caller kills it and does not use it.
    """
    if sys.platform != 'win32':
        return True
    if job is None:
        return False
    try:
        from shared import win_job
        if not win_job.assign_process(job, proc):
            return False
        psutil.Process(proc.pid).resume()
    except Exception as exc:  # noqa: BLE001 -- any failure means the child is not limited
        _not_limited(exc)
        return False
    return True


def release_job(job):
    """Close the Job Object (kill-on-close ends anything still in it)."""
    if job is None:
        return
    try:
        from shared import win_job
        win_job.close_job(job)
    except Exception as exc:  # noqa: BLE001 -- cleanup must not raise
        logger.warning("Could not close the scene reader's job object: %s", exc.__class__.__name__)


def _tree(pid):
    try:
        parent = psutil.Process(pid)
        return [parent, *parent.children(recursive=True)]
    except psutil.Error:
        return []


def resident_bytes(proc):
    """The resident memory of ``proc`` and its children, in bytes (0 once gone)."""
    total = 0
    for member in _tree(proc.pid):
        try:
            total += member.memory_info().rss
        except psutil.Error:
            continue
    return total


def kill_tree(proc):
    """Kill ``proc`` and its children, wait up to 5 s for them, then reap ``proc``."""
    members = _tree(proc.pid)
    for member in members:
        try:
            member.kill()
        except psutil.Error:
            continue
    psutil.wait_procs(members, timeout=REAP_SECONDS)
    try:
        proc.kill()
        proc.wait(timeout=REAP_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        logger.warning("The scene reader (pid %s) did not end after it was killed.", proc.pid)
