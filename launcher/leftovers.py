# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What an earlier launcher left running is ended before anything else (#610).

:func:`take_over` reads the record once, right after the instance lock was
taken. The recorded launcher comes first: while it still runs (after
repeated checks, since an ending launcher has already let the lock go)
nothing counts and nothing is stopped.

:func:`close_earlier` handles the entries of that reading that are still
the recorded processes (``launcher.record_identity``). They get time to end
by themselves, as each watches its launcher; what is left is then killed,
checked again right before. The tray and Caddy are killed alone (programs
the tray opened are the user's), the others with the processes below them.
Caddy watches nothing, so it is not waited for: it goes once the others
were handled. An entry leaves the record only when its process was seen to
be gone.
"""
from __future__ import annotations

import contextlib
import logging
import os
import time
from dataclasses import dataclass
from typing import Callable, List, Optional

import psutil

from launcher import record_file, record_identity
from launcher.children_record import ChildrenRecord
from launcher.record_file import CADDY, MANAGER, SETUP, TRAY, UNATTENDED_SETUP, WORKER
from shared.processes_below import processes_below
from shared.stop_limits import LEFTOVER_WAIT_SECONDS

logger = logging.getLogger(__name__)

WAITING = "Closing what an earlier Sethlans left running"
TREE_ROLES = frozenset({MANAGER, SETUP, UNATTENDED_SETUP, WORKER})
LABELS = {MANAGER: "the manager", SETUP: "setup", UNATTENDED_SETUP: "unattended setup", WORKER: "the worker",
          TRAY: "the tray", CADDY: "the web server (Caddy)"}


@dataclass(frozen=True)
class Limits:
    wait: float = LEFTOVER_WAIT_SECONDS  # for them to end by themselves
    killed: float = 5.0  # for a killed process to be gone
    launcher: float = 5.0  # for an ending launcher to be gone
    poll: float = 0.25


LIMITS = Limits()
Wait = Callable[[float], object]


class StillRunning(RuntimeError):
    """A command that changes settings or data found something it could not end."""


def blocked_reason(roles: List[str]) -> str:
    names = ", ".join(dict.fromkeys(LABELS[role] for role in roles))
    return (f"Sethlans could not close what an earlier Sethlans left running: {names}. "
            "Restart the computer, then try again.")


def _launcher_runs(entry: Optional[record_file.Entry], limits: Limits, wait: Wait, clock) -> bool:
    if entry is None or entry.pid == os.getpid():
        return False
    deadline = clock() + limits.launcher
    while record_identity.launcher_looks_alive(entry):
        if clock() >= deadline:
            return True
        wait(limits.poll)
    return False


def take_over(settings_dir, *, report: record_file.Report = logger.warning, persist: bool = True,
              wait: Wait = time.sleep, clock=time.monotonic) -> Optional[ChildrenRecord]:
    """The record from its first reading; ``None`` while the recorded launcher still runs."""
    reading = record_file.read(settings_dir, report)
    if _launcher_runs(reading.launcher, LIMITS, wait, clock):
        logger.warning("The launcher of this settings folder still runs; nothing is stopped")
        return None
    return ChildrenRecord(settings_dir, reading.children, persist=persist)


def _still_there(record: ChildrenRecord, entries: list) -> list:
    """``entries`` without those seen to be gone, which leave the record."""
    left = []
    for entry in entries:
        if record_identity.look(entry) == record_identity.GONE:
            record.drop(entry)
        else:
            left.append(entry)
    return left


def _wait_gone(record: ChildrenRecord, entries: list, seconds: float, wait: Wait, clock) -> list:
    deadline = clock() + seconds
    entries = _still_there(record, entries)
    while entries and clock() < deadline:
        wait(LIMITS.poll)
        entries = _still_there(record, entries)
    return entries


def _ended(process) -> bool:
    try:
        return not process.is_running() or process.status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True
    except psutil.Error:
        return False


def _suspend(process) -> None:
    with contextlib.suppress(psutil.Error, OSError):
        process.suspend()  # it starts nothing between the listing and the kill


def _resume(process) -> None:
    with contextlib.suppress(psutil.Error, OSError):
        process.resume()


def _kill_checked(entry: record_file.Entry) -> list:
    """Kill ``entry``'s process if it still is the recorded one; the processes below it that were
    killed too. psutil refuses to kill through an object whose PID was given away since."""
    process = psutil.Process(entry.pid)  # before the check, so the kill means what was checked
    if record_identity.look(entry) != record_identity.OURS:
        return []
    below, killed = [], False
    try:
        if entry.role in TREE_ROLES:
            _suspend(process)
            below = [child for child in processes_below(process) if child.pid != os.getpid()]
            if record_identity.look(entry) != record_identity.OURS:
                return []
        logger.warning("Ending %s (pid %s) that an earlier Sethlans left running", LABELS[entry.role], entry.pid)
        process.kill()
        killed = True
    finally:
        if not killed and entry.role in TREE_ROLES:
            _resume(process)  # on every way out, also Ctrl+C: nothing is left suspended
    for child in below:
        try:
            child.kill()
        except psutil.NoSuchProcess:
            pass
        except (psutil.Error, OSError) as exc:
            logger.warning("Could not kill pid %s below pid %s: %s", child.pid, entry.pid, exc)
    return below


def _kill_all(record: ChildrenRecord, entries: list, wait: Wait, clock) -> list:
    """Kill ``entries``; those still there afterwards."""
    below = []
    for entry in entries:
        try:
            below += _kill_checked(entry)
        except psutil.NoSuchProcess:
            pass  # it ended on its own
        except (psutil.Error, OSError) as exc:
            logger.warning("Could not end %s (pid %s): %s", LABELS[entry.role], entry.pid, exc)
    left = _wait_gone(record, entries, LIMITS.killed, wait, clock)
    deadline = clock() + LIMITS.killed  # what was below must let go of its files and ports too
    while clock() < deadline and not all(_ended(process) for process in below):
        wait(LIMITS.poll)
    return left


def close_earlier(record: Optional[ChildrenRecord], *, wait: Wait = time.sleep, clock=time.monotonic,
                  on_waiting: Callable[[], None] = lambda: None) -> List[str]:
    """End what the first reading of ``record`` still finds running; the roles that could not be ended.

    ``wait`` may raise (a quit): what was not seen to be gone then stays on record.
    """
    if record is None:
        return []
    listed = record.listed()
    earlier = [entry for entry in record.earlier if entry in listed]
    counted = [entry for entry in _still_there(record, earlier) if record_identity.look(entry) == record_identity.OURS]
    record.blocked = bool(counted)  # until seen otherwise, also when the wait is broken off
    if not counted:
        return []
    on_waiting()
    others = [entry for entry in counted if entry.role != CADDY]
    others = _wait_gone(record, others, LIMITS.wait, wait, clock)
    left = _kill_all(record, others, wait, clock)
    left += _kill_all(record, [entry for entry in counted if entry.role == CADDY], wait, clock)
    record.blocked = bool(left)
    return [entry.role for entry in left]


def require_closed(record: ChildrenRecord) -> None:
    """:func:`close_earlier` for a command; :class:`StillRunning` when something stays."""
    def _say() -> None:
        logger.info(WAITING)
        print(WAITING)

    left = close_earlier(record, on_waiting=_say)
    if left:
        raise StillRunning(f"{blocked_reason(left)} Nothing was changed.")
