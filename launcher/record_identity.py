# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Is a recorded process still the one that was recorded (#610)?

It is when the process exists and is no zombie, belongs to this account,
runs the recorded program and has the recorded start mark. A PID, a name or
a port alone never says so.

* A child (:func:`look`): every test must pass. Any doubt is
  :data:`NOT_OURS`, and such a process is never stopped.
* The launcher (:func:`launcher_looks_alive`): the other way round. With the
  same PID and start mark, only an account or a program that can be read
  and differs makes it gone.
"""
from __future__ import annotations

import os
import sys

import psutil

from launcher import record_file
from shared import process_mark
from shared.frozen_paths import is_frozen

OURS = "ours"  # still the recorded process
GONE = "gone"  # seen to be gone: the entry can be dropped
NOT_OURS = "not ours"  # something is there that is not, or cannot be shown to be, the recorded one


def _program_shown_by(role: str, pid: int) -> int:
    """The process that tells the program of ``pid``, a process just started.

    A macOS framework Python (python.org, Homebrew) starts itself again under the same PID as another
    program, so right after its start ``pid`` still shows the first one. From source, every child but
    Caddy runs the launcher's own Python, and the launcher is long past that: its program is the one.
    """
    if sys.platform == "darwin" and not is_frozen() and role != record_file.CADDY:
        return os.getpid()
    return pid


def describe(role: str, pid: int) -> record_file.Entry:
    """The entry of the running process ``pid``; raises when it cannot be told."""
    mark = process_mark.start_mark(pid)
    exe = psutil.Process(_program_shown_by(role, pid)).exe()
    if not exe:
        raise OSError(f"the program of process {pid} cannot be read")
    return record_file.Entry(role, pid, mark, exe)


def _same_account(process) -> bool:
    uids = getattr(process, "uids", None)  # POSIX only
    if uids is not None:
        return uids().effective == os.geteuid()
    return process.username() == psutil.Process().username()


def _same_program(running: str, recorded: str) -> bool:
    return os.path.normcase(running) == os.path.normcase(recorded)


def look(entry: record_file.Entry) -> str:
    """:data:`OURS`, :data:`GONE` or :data:`NOT_OURS` for a recorded child."""
    try:
        mark = process_mark.start_mark(entry.pid)
        if not process_mark.same_mark(entry.mark, mark):
            return GONE
        process = psutil.Process(entry.pid)
        ours = _same_account(process) and _same_program(process.exe(), entry.exe)
    except (process_mark.ProcessGone, psutil.NoSuchProcess):  # the latter covers a zombie
        return GONE
    except Exception:  # noqa: BLE001 - every doubt means it is not ours
        return NOT_OURS
    return OURS if ours else NOT_OURS


def launcher_looks_alive(entry: record_file.Entry) -> bool:
    """False only when the recorded launcher is seen to be gone, or to be something else."""
    try:
        if not process_mark.same_mark(entry.mark, process_mark.start_mark(entry.pid)):
            return False
        process = psutil.Process(entry.pid)
    except (process_mark.ProcessGone, psutil.NoSuchProcess):
        return False
    except Exception:  # noqa: BLE001 - a doubt: it still runs
        return True
    try:
        if not _same_account(process):
            return False
    except Exception:  # noqa: BLE001
        pass
    try:
        exe = process.exe()
    except Exception:  # noqa: BLE001
        return True
    return not exe or _same_program(exe, entry.exe)
