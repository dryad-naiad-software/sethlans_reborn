# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fake processes for the tests of the launcher's record of its children (#610)."""
from __future__ import annotations

import psutil

from launcher import record_file, record_identity
from shared import process_mark
from shared.process_mark import ProcessGone, StartMark

EXE = "/opt/sethlans/run_worker"
ACCOUNT = "me"


def entry(role="worker", pid=100, started=50.0, boot_id="", exe=EXE) -> record_file.Entry:
    return record_file.Entry(role, pid, StartMark(started, boot_id), exe)


class Process:
    """What ``record_identity`` asks of a ``psutil.Process`` (POSIX form: ``uids``)."""

    def __init__(self, system, pid):
        self.system, self.pid = system, pid
        self.facts = system.table[pid]

    def _fact(self, name):
        value = self.facts[name]
        if isinstance(value, Exception):
            raise value
        return value

    def exe(self):
        return self._fact("exe")

    def username(self):
        return self._fact("user")


class System:
    """A table of processes that stands in for psutil and the start marks."""

    def __init__(self, mocker):
        self.table = {}
        mocker.patch.object(record_identity.psutil, "Process", side_effect=self._process)
        mocker.patch.object(process_mark, "start_mark", side_effect=self._mark)

    def add(self, pid=100, mark=StartMark(50.0), exe=EXE, user=ACCOUNT):
        self.table[pid] = {"mark": mark, "exe": exe, "user": user}

    def _process(self, pid=None):
        if pid is None:  # this process, for its account
            return type("Me", (), {"username": lambda _self: ACCOUNT})()
        if pid not in self.table:
            raise psutil.NoSuchProcess(pid)
        return Process(self, pid)

    def _mark(self, pid):
        if pid not in self.table:
            raise ProcessGone(pid)
        value = self.table[pid]["mark"]
        if isinstance(value, Exception):
            raise value
        return value
