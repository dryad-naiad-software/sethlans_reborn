# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What must hold for the slot's Zen before Unreal starts on Linux (UL-ZEN-2).

An editor that finds the slot's Zen in a state it does not expect ends
processes by port or by program path, and the user's own Zen runs from the
same engine file. ``before_start`` leaves it nothing to find:

1. the slot's own Zen is stopped (``stop_slot_zen``): only a process that
   passes ``zen_private.is_farm_zenserver`` for this slot. Its shutdown event
   in ``/tmp`` is not used: its name holds only the port;
2. nobody holds the lock file in the slot's data folder;
3. Unreal's server table has no live process on the slot's port (``zen_table``).

A failure is remembered. ``hold_reason`` looks again at 2 and 3 and gives the
cause until they pass. It is meant for ``runtime.status``, so that the worker
offers no Unreal until then; nothing calls it yet (#753).

Where Unreal has no such table (``server_table`` is None) nothing here applies.
"""
import errno
import logging
import os
import stat
import sys
import threading
import time
from typing import Callable, Dict, Iterable, List, NamedTuple, Optional, Tuple

import psutil

from sethlans_worker_agent.unreal_executor import winpath, zen_private, zen_table
from sethlans_worker_agent.unreal_executor.process_wait import wait_gone
from sethlans_worker_agent.utils.process_scan import fresh_processes

logger = logging.getLogger(__name__)

SERVER_TABLES = {'linux': '/dev/shm/UnrealEngineZen'}  # nosec B108 - only read; ZenServerState.cpp:267
LOCK_FILE = '.lock'
STOP_SECONDS = 20.0  # a server writes its index to disk before it ends; Unreal itself waits 25 s
KILL_SECONDS = 5.0
RECHECK_SECONDS = 10.0

LOCK_HELD = ("Another program holds the farm's Unreal cache. Close other Unreal programs of this worker, or restart the "
             "computer.")
LOCK_UNREADABLE = "The lock file of the farm's Unreal cache cannot be checked. Restart the computer."


class _Slot(NamedTuple):
    cache_dir: str
    port: int
    slot: int
    table: str


_lock = threading.Lock()  # leaf lock, held during the file checks: no recheck holds the lock file while Unreal starts
_holds: Dict[_Slot, Tuple[str, float]] = {}  # the reason and when it was found


def server_table() -> Optional[str]:
    return SERVER_TABLES.get(sys.platform)


def _signal(procs: Iterable, name: str) -> None:
    for proc in procs:
        try:
            getattr(proc, name)()  # psutil compares the start of the process first: never a later one on its PID
        except (psutil.Error, OSError) as exc:
            logger.warning("The farm's Zen server %s could not be stopped (%s).", proc.pid, type(exc).__name__)


def stop_slot_zen(cache_dir, slot: int, process_iter: Callable = fresh_processes, wait: Callable = wait_gone) -> List:
    """End the slot's own Zen; returns what is still there. Never raises, at most 25 s."""
    alive = [proc for proc in process_iter() if zen_private.is_farm_zenserver(proc, cache_dir, slot=slot)]
    for name, seconds in (('terminate', STOP_SECONDS), ('kill', KILL_SECONDS)):
        if alive:
            _signal(alive, name)
            alive = wait(alive, seconds)
    return alive


def _try_lock(path: str) -> None:
    """Take and give back the lock, as Unreal does to test it; ``BlockingIOError`` when it is held."""
    import fcntl
    handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            raise OSError(errno.EINVAL, 'not a regular file')
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(handle, fcntl.LOCK_UN)  # the close is not enough: a program being started shares the open file
    finally:
        os.close(handle)


def lock_problem(cache_dir, slot: int, try_lock: Callable[[str], None] = _try_lock) -> str:
    try:
        try_lock(winpath.join(zen_private.zen_data_dir(cache_dir, slot), LOCK_FILE))
    except FileNotFoundError:
        return ''
    except BlockingIOError:
        return LOCK_HELD
    except OSError:
        return LOCK_UNREADABLE
    return ''


def _files_problem(slot: _Slot) -> str:
    return lock_problem(slot.cache_dir, slot.slot) or zen_table.problem(slot.table, slot.port)


def before_start(cache_dir, port: int, slot: int = 0, table: Optional[str] = None, stop: Callable = stop_slot_zen,
                 clock: Callable[[], float] = time.monotonic) -> str:
    """Why Unreal may not start in ``slot`` now, or ''. ``table``: ``server_table()``."""
    if table is None:
        return ''
    left = stop(cache_dir, slot)
    key = _Slot(str(cache_dir), int(port), slot, table)
    with _lock:
        reason = LOCK_HELD if left else _files_problem(key)
        if reason:
            _holds[key] = (reason, clock())
        else:
            _holds.pop(key, None)
    return reason


def hold_reason(clock: Callable[[], float] = time.monotonic) -> str:
    """Why this worker should offer no Unreal, or ''; looks again at most every ``RECHECK_SECONDS``."""
    with _lock:
        for key, (reason, since) in list(_holds.items()):
            now = clock()
            if now - since >= RECHECK_SECONDS:
                reason = _files_problem(key)
                if not reason:
                    del _holds[key]
                    continue
                _holds[key] = (reason, now)
            return reason
    return ''


def reset_for_tests() -> None:
    with _lock:
        _holds.clear()
