# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The launcher's list of its children, kept in memory and written whole (#610).

:class:`ChildrenRecord` starts from the first reading of the record file
(its :attr:`~ChildrenRecord.earlier` entries, the only ones ever waited
for or killed) and the launcher's own entry. Each new child is added right
after it starts and removed once it was seen to end; an earlier entry is
removed through :meth:`~ChildrenRecord.drop`. The file is never read back.
A write that fails is logged and stops nothing.

One lock guards the list and the write. Nothing else is locked or waited
for while it is held, and no caller holds a lock of its own when it comes
here (the Caddy supervisor tells of a spawn after it let its lock go).

The launcher binds one record once it holds the instance lock; without one
(another command, a container, a test) :func:`note`, :func:`prune` and
:func:`close` do nothing.
"""
from __future__ import annotations

import logging
import os
import subprocess
import threading
from typing import List, Optional, Tuple

import psutil

from launcher import record_file, record_identity
from launcher.record_file import CADDY, SETUP, UNATTENDED_SETUP  # noqa: F401 - the roles callers name

logger = logging.getLogger(__name__)


class ChildrenRecord:
    """``persist=False``: only kept in memory (data removal, which deletes the file)."""

    def __init__(self, settings_dir, earlier=(), *, persist: bool = True) -> None:
        self.settings_dir = settings_dir
        self.earlier: Tuple[record_file.Entry, ...] = tuple(earlier)
        self.blocked = False  # something of an earlier launcher could not be ended
        self._persist = persist
        self._lock = threading.Lock()
        self._old: List[record_file.Entry] = list(self.earlier)
        self._new: List[Tuple[record_file.Entry, subprocess.Popen]] = []
        self._launcher: Optional[record_file.Entry] = None
        self._closed = False

    def open(self) -> None:
        """Write the launcher's own entry beside the earlier ones."""
        try:
            launcher = record_identity.describe(record_file.LAUNCHER, os.getpid())
        except Exception as exc:  # noqa: BLE001 - never a reason not to start
            logger.warning("The launcher could not be written into its record: %s", exc)
            launcher = None
        with self._lock:
            self._launcher = launcher
            self._write()

    def add(self, role: str, proc: subprocess.Popen) -> None:
        """Add a child just started; never raises."""
        try:
            if psutil.Process(proc.pid).ppid() != os.getpid():  # only ever a process we started
                raise ValueError("it is not a child of this launcher")
            entry = record_identity.describe(role, proc.pid)
        except Exception as exc:  # noqa: BLE001 - it may have ended already
            logger.warning("The %s (pid %s) was not written into the launcher's record: %s", role, proc.pid, exc)
            return
        with self._lock:
            self._forget_ended()
            self._new.append((entry, proc))
            self._write()

    def prune(self) -> None:
        """Remove the children seen to have ended."""
        with self._lock:
            if self._forget_ended():
                self._write()

    def listed(self) -> Tuple[record_file.Entry, ...]:
        with self._lock:
            return (*self._old, *(entry for entry, _proc in self._new))

    def drop(self, entry: record_file.Entry) -> None:
        """An earlier entry's process was seen to be gone."""
        with self._lock:
            if entry in self._old:
                self._old.remove(entry)
                self._write()

    def close(self) -> None:
        """The orderly end: the launcher takes itself off; children not seen to end stay."""
        with self._lock:
            self._forget_ended()
            self._launcher = None
            self._write()
            self._closed = True  # the lock is let go next: nothing is written after this

    def _forget_ended(self) -> bool:
        """With the lock held; True when something was removed."""
        running = [(entry, proc) for entry, proc in self._new if proc.poll() is None]
        removed = len(running) != len(self._new)
        self._new = running
        return removed

    def _write(self) -> None:
        """With the lock held."""
        if not self._persist or self._closed:
            return
        try:
            record_file.write(self.settings_dir, self._launcher,
                              [*self._old, *(entry for entry, _proc in self._new)])
        except Exception as exc:  # noqa: BLE001 - a failed write never stops a start
            logger.warning("The record of the launcher's processes could not be written: %s", exc)


_record: Optional[ChildrenRecord] = None


def bind(record: ChildrenRecord) -> None:
    """``record`` is this launcher's; it is written at once."""
    global _record
    _record = record
    record.open()


def current() -> Optional[ChildrenRecord]:
    return _record


def note(role: str, proc) -> None:
    if _record is not None:
        _record.add(role, proc)


def prune() -> None:
    if _record is not None:
        _record.prune()


def close() -> None:
    """:meth:`ChildrenRecord.close` for the bound record, which is then unbound."""
    global _record
    record, _record = _record, None
    if record is not None:
        record.close()
