# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unreal's table of running Zen servers on Linux (UL-ZEN-2).

One shared memory object per computer, whatever ``HOME`` is. An editor that
finds its port in it ends the PID written there without looking at what
that is, and an entry can outlive its server. So before a start no entry with
the farm's port may name a live process.

Layout and the meaning of "live", UE 5.8.4: ``ZenServerState.h:16-37`` (64
bytes an entry: PID at 0, the port asked for at 4, the port in use at 52) and
``ZenServerState.cpp`` (``IsProcessRunning``: a process that may not be
signalled is live, a finished one that nobody reaped is not; every other
doubt is live). The file is only ever read.

This is a check, not a guard: an account that can write to the table can keep
Unreal from starting here, and an entry written after the check can still make
Unreal end a process of the worker's account.
"""
import errno
import os
import stat
import struct
from pathlib import Path
from typing import Callable, Iterator, Tuple

MAX_BYTES = 64 * 1024
ENTRY_BYTES = 64
_PID_AND_PORT = struct.Struct('<IH')
_PORT_IN_USE = struct.Struct('<H')
_PORT_IN_USE_AT = 52
_MAX_PID = 2 ** 31 - 1  # above it a PID is no process but a group or "everything" to the system

FOREIGN = ("Another account on this computer started Unreal's Zen first. Restart the computer, or run the worker under "
           "that account.")
OLD_ENTRY = "An old entry in Unreal's server list points to a running program. Restart the computer to clear it."
UNREADABLE = "Unreal's server list on this computer cannot be read. Restart the computer."


def entries(data: bytes) -> Iterator[Tuple[int, int, int]]:
    """``(pid, port asked for, port in use)`` of every used entry."""
    for start in range(0, len(data) - ENTRY_BYTES + 1, ENTRY_BYTES):
        pid, wanted = _PID_AND_PORT.unpack_from(data, start)
        if pid:
            yield pid, wanted, _PORT_IN_USE.unpack_from(data, start + _PORT_IN_USE_AT)[0]


def _finished(pid: int, proc: Path) -> bool:
    try:
        text = (proc / str(pid) / 'stat').read_bytes()
        return text[text.rindex(b')') + 1:].split()[0] == b'Z'
    except (OSError, ValueError, IndexError):
        return False


def is_live(pid: int, signal_zero: Callable[[int, int], None] = None, proc: Path = Path('/proc')) -> bool:
    if os.name != 'posix' and signal_zero is None:
        raise RuntimeError("Windows takes signal 0 for Ctrl+C")
    if not 0 < pid <= _MAX_PID:
        return True
    try:
        (signal_zero or os.kill)(pid, 0)
    except OSError as exc:
        return exc.errno != errno.ESRCH
    return not _finished(pid, proc)


def _read(path: str) -> bytes:
    """The table; ``PermissionError`` when it is another account's."""
    handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        found = os.fstat(handle)
        if found.st_uid != os.geteuid():
            raise PermissionError(errno.EPERM, 'owned by another account')
        if not stat.S_ISREG(found.st_mode):
            raise OSError(errno.EINVAL, 'not a regular file')
        data = b''
        while len(data) < MAX_BYTES and (chunk := os.read(handle, MAX_BYTES - len(data))):
            data += chunk
        return data
    finally:
        os.close(handle)


def problem(path: str, port: int, read: Callable[[str], bytes] = _read, live: Callable[[int], bool] = is_live) -> str:
    """Why no Unreal may start with ``port``, or ''."""
    try:
        data = read(path)
    except FileNotFoundError:
        return ''
    except PermissionError:
        return FOREIGN
    except OSError:
        return UNREADABLE
    named = {pid for pid, wanted, in_use in entries(data) if port in (wanted, in_use)}
    return OLD_ENTRY if any(live(pid) for pid in named) else ''
