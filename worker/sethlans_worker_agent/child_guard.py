# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
macOS: the worker's children end with the worker (#640).

macOS has neither Windows' Job Object nor Linux's parent-death signal. A
small child of the worker, the guard (``child_guard_main``), reads a pipe
whose only write end the worker holds; when the worker ends the kernel closes
it, and the guard kills what :func:`add` told it about. Windows and Linux
start no guard.

The guard must see end-of-file only when the worker has ended. So the write
end is closed in one case alone: after a guard that no longer takes lines was
killed and seen to end. One that cannot be seen to end keeps its write end
open for the life of the worker.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Optional

import psutil

from sethlans_worker_agent import child_guard_main
from shared import process_mark

logger = logging.getLogger(__name__)

PLATFORM = sys.platform
FLAG = '--child-guard'  # run_worker.py's private first argument
KILL_WAIT_SECONDS = 2.0
_NOT_GUARDED = "Process %s will not be ended automatically if the worker dies: %s"

_lock = threading.Lock()  # leaf lock: guards everything below
_guard: Optional[subprocess.Popen] = None
_write_fd: Optional[int] = None
_children: dict = {}  # pid -> start mark, to tell a new guard
_stuck: list = []  # (guard, write end) of guards not seen to end; never closed


def add(process) -> None:
    """Have ``process``, a child just started, ended with the worker. Never raises."""
    if PLATFORM != 'darwin':
        return
    try:
        pid = process.pid
        mark = _mark_of_own_child(pid)
        if mark is None:
            return
        with _lock:
            failure = _tell(pid, mark)
    except Exception as exc:  # noqa: BLE001 - Blender and Caddy run without a guard too
        failure = exc
    if failure is not None:  # logged with the lock released
        logger.warning(_NOT_GUARDED, getattr(process, 'pid', None), failure)


def _mark_of_own_child(pid: int) -> Optional[process_mark.StartMark]:
    """The start mark of ``pid``; None when it is gone or no child of this worker."""
    try:
        mark = process_mark.start_mark(pid)
        # After the mark: a PID given away before this check is not our child's.
        return mark if psutil.Process(pid).ppid() == os.getpid() else None
    except (process_mark.ProcessGone, psutil.NoSuchProcess):
        return None


def _tell(pid: int, mark: process_mark.StartMark) -> Optional[Exception]:
    """With the lock held: tell the guard of one child; why that failed, else None."""
    for known, noted in list(_children.items()):
        if child_guard_main.ended(known, noted):
            del _children[known]
    _children[pid] = mark
    if _guard is not None:
        if _write(pid, mark):
            return None
        _lose()
    try:  # one new guard, told every child that still runs
        _start()
        if not all(_write(child, noted) for child, noted in _children.items()):
            raise OSError("the guard's pipe did not take a whole line")
    except Exception as exc:  # noqa: BLE001 - no further try until the next child
        _lose()
        return exc
    return None


def _command() -> list:
    """This worker's own program, as the guard."""
    if getattr(sys, 'frozen', False):
        return [sys.executable, FLAG]
    return [sys.executable, str(Path(__file__).resolve().parents[1] / 'run_worker.py'), FLAG]


def _start() -> None:
    """With the lock held: start a guard on a new pipe."""
    global _guard, _write_fd
    environment = {key: value for key, value in os.environ.items() if not key.startswith('SETHLANS_')}
    read_fd, write_fd = os.pipe()  # neither end is inherited by other children
    try:
        os.set_blocking(write_fd, False)
        _guard = subprocess.Popen(_command(), stdin=read_fd, stdout=subprocess.DEVNULL,
                                  env=environment, start_new_session=True)
        _write_fd = write_fd
    except BaseException:
        os.close(write_fd)
        raise
    finally:
        os.close(read_fd)


def _write(pid: int, mark: process_mark.StartMark) -> bool:
    """One line in one write, far below PIPE_BUF; False means that the guard is lost."""
    line = (json.dumps({'pid': pid, 'started': mark.started, 'boot_id': mark.boot_id}) + '\n').encode('ascii')
    try:
        return os.write(_write_fd, line) == len(line)
    except OSError:
        return False


def _lose() -> None:
    """With the lock held: kill the guard, and close its pipe only once it is seen to have ended."""
    global _guard, _write_fd
    guard, write_fd, _guard, _write_fd = _guard, _write_fd, None, None
    if guard is None:
        return
    try:
        guard.kill()
        guard.wait(timeout=KILL_WAIT_SECONDS)
    except Exception:  # noqa: BLE001 - not seen to end: an end-of-file would have it kill the children
        _stuck.append((guard, write_fd))
        return
    os.close(write_fd)
