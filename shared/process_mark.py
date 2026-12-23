# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The start mark of a process (#610): what tells it from a later one with the same PID.

* Linux: the start ticks since boot (field 22 of ``/proc/<pid>/stat``) with
  the kernel's boot id. No clock change moves either.
* Windows and macOS: psutil's create time, which the system fixes when the
  process starts.

:func:`start_mark` has three answers: the mark; :class:`ProcessGone` (no
such process, or a zombie); any other exception, which means it could not
be told (access denied, unreadable ``/proc``, psutil missing) and must
never be read as "gone".
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import NamedTuple

try:
    import psutil
except ImportError:  # pragma: no cover - a doubt, never "gone"
    psutil = None  # type: ignore[assignment]

_LINUX = sys.platform.startswith("linux")
_PROC = Path("/proc")
_BOOT_ID = "sys/kernel/random/boot_id"
_DEAD_STATES = (b"Z", b"X", b"x")
# /proc/<pid>/stat after the last ")": the state is field 3, the start ticks field 22.
_START_TICKS_INDEX = 22 - 3
# psutil create times this close are the same process.
# Checked with psutil 7.0.0; check macOS clock steps again before raising the pin.
CREATE_TIME_TOLERANCE_SECONDS = 1.0


class ProcessGone(Exception):
    """No process has this PID, or only a zombie."""


class StartMark(NamedTuple):
    started: float  # Linux: ticks since boot; elsewhere: create time
    boot_id: str = ""  # Linux only


def _read(name: str) -> bytes:
    return (_PROC / name).read_bytes()


def _linux_mark(pid: int) -> StartMark:
    try:
        stat = _read(f"{pid}/stat")
    except ProcessLookupError as exc:  # it ended while being read
        raise ProcessGone(pid) from exc
    except FileNotFoundError as exc:
        _read("self/stat")  # no readable /proc at all: this raises, and that is a doubt
        raise ProcessGone(pid) from exc
    # The command name may hold spaces and ")": count after the last one.
    fields = stat[stat.rindex(b")") + 1:].split()
    if fields[0] in _DEAD_STATES:
        raise ProcessGone(pid)
    boot_id = _read(_BOOT_ID).decode("ascii").strip()
    if not boot_id:
        raise ValueError("empty boot id")
    return StartMark(int(fields[_START_TICKS_INDEX]), boot_id)


def _psutil_mark(pid: int) -> StartMark:
    if psutil is None:
        raise RuntimeError("psutil is not available")
    try:
        process = psutil.Process(pid)  # new every time: an instance caches its create time
        created = process.create_time()
        try:
            status = process.status()
        except psutil.AccessDenied:
            status = None  # a zombie cannot be told; the create time still can
    except psutil.NoSuchProcess as exc:  # also ZombieProcess
        raise ProcessGone(pid) from exc
    if status == psutil.STATUS_ZOMBIE:
        raise ProcessGone(pid)
    return StartMark(created)


def start_mark(pid: int) -> StartMark:
    """The mark of the running process ``pid`` (module doc)."""
    return _linux_mark(pid) if _LINUX else _psutil_mark(pid)


def same_mark(first: StartMark, second: StartMark) -> bool:
    """True when both marks name one process: on Linux the same ticks of the same boot."""
    if first.boot_id or second.boot_id:
        return first == second
    return abs(first.started - second.started) <= CREATE_TIME_TOLERANCE_SECONDS
