# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The guard process: ``run_worker --child-guard`` (#640, ``child_guard``).

Its stdin is a pipe whose only write end the worker holds, one JSON line for
each child of the worker. End-of-file means the worker has ended, however it
ended: every child that still is the same process is killed, with what is
below it, and the guard ends. It takes no lock, opens no socket and starts
nothing. It imports the standard library, psutil and the two ``shared``
modules only.
"""
from __future__ import annotations

import json
import os
import signal

import psutil

from shared import process_mark
from shared.processes_below import processes_below

# A terminal's hangup, or a stop by program name, must not end the guard before the worker.
IGNORED_SIGNALS = ('SIGINT', 'SIGTERM', 'SIGHUP')


def ended(pid: int, mark: process_mark.StartMark) -> bool:
    """True when the marked process is seen to be gone; a doubt is not "gone"."""
    try:
        return not process_mark.same_mark(mark, process_mark.start_mark(pid))
    except process_mark.ProcessGone:
        return True
    except Exception:  # noqa: BLE001 - a doubt
        return False


def _note(children: dict, line: bytes) -> None:
    """Take up one line; one that cannot be read is skipped."""
    try:
        entry = json.loads(line)
        pid, started, boot_id = entry['pid'], entry['started'], entry['boot_id']
        if not (type(pid) is int and pid > 0 and type(started) in (int, float) and type(boot_id) is str):
            return
    except (ValueError, TypeError, KeyError, RecursionError):
        return
    for known, mark in list(children.items()):
        if ended(known, mark):
            del children[known]
    children[pid] = process_mark.StartMark(started, boot_id)


def read_children(fd: int):
    """The children told of, read up to end-of-file; None when the pipe cannot be read."""
    children, pending = {}, b''
    while True:
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            return None  # not end-of-file: the worker may well be alive
        if not chunk:
            return children
        *lines, pending = (pending + chunk).split(b'\n')
        for line in lines:
            _note(children, line)


def end(pid: int, mark: process_mark.StartMark) -> None:
    """Kill the marked process and what is below it; in doubt nothing. Never raises."""
    try:
        process = psutil.Process(pid)  # before the check, so the kill means what was checked
        if not process_mark.same_mark(mark, process_mark.start_mark(pid)):
            return
        below = processes_below(process)
        if not process_mark.same_mark(mark, process_mark.start_mark(pid)):
            return
    except Exception:  # noqa: BLE001 - gone, or a doubt
        return
    for target in (process, *below):
        try:
            target.kill()  # psutil refuses a PID that was given away since
        except Exception:  # noqa: BLE001 - already gone, or not ours to kill
            pass


def main() -> int:
    for name in IGNORED_SIGNALS:
        number = getattr(signal, name, None)  # no SIGHUP on Windows
        if number is not None:
            signal.signal(number, signal.SIG_IGN)
    children = read_children(0)
    if children is None:
        return 1
    for pid, mark in children.items():
        end(pid, mark)
    return 0
