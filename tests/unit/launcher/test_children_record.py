# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The launcher's list of its children and its writes (#610)."""
from __future__ import annotations

import os
import threading

import pytest

from launcher import children_record as cr
from launcher import record_file as rf
from tests.unit.launcher._record_fakes import entry


class _Proc:
    def __init__(self, pid):
        self.pid, self.code = pid, None

    def poll(self):
        return self.code


@pytest.fixture
def system(mocker, settings_dir):
    """Every PID is a child of this process, running the program named after it."""
    mocker.patch.object(cr.psutil, "Process").return_value.ppid.return_value = os.getpid()
    mocker.patch.object(cr.record_identity, "describe", side_effect=lambda role, pid: entry(role, pid))
    return settings_dir


def _on_file(settings_dir):
    reading = rf.read(settings_dir, pytest.fail)
    return reading.launcher, {(child.role, child.pid) for child in reading.children}


def test_the_record_follows_the_children_from_start_to_orderly_end(system):
    """#610: launcher and earlier entries first; a child seen to end leaves; at the end the
    launcher leaves and what was not seen to end stays."""
    cr.bind(cr.ChildrenRecord(system, [entry("manager", pid=7)]))
    assert _on_file(system) == (entry("launcher", os.getpid()), {("manager", 7)})
    worker, tray = _Proc(11), _Proc(12)
    cr.note("worker", worker)
    cr.note("tray", tray)

    worker.code = 0
    cr.prune()
    assert _on_file(system)[1] == {("manager", 7), ("tray", 12)}

    record = cr.current()
    cr.close()
    record.add("worker", _Proc(13))  # a late Caddy respawn: the lock is free by now
    assert _on_file(system) == (None, {("manager", 7), ("tray", 12)})


def test_a_caddy_respawn_during_a_worker_start_loses_no_entry(mocker, system):
    """#610: two threads add while the other is inside its add."""
    both = threading.Barrier(2, timeout=5)

    def _describe(role, pid):
        if pid != os.getpid():
            both.wait()
        return entry(role, pid)

    mocker.patch.object(cr.record_identity, "describe", side_effect=_describe)
    cr.bind(cr.ChildrenRecord(system))
    threads = [threading.Thread(target=cr.note, args=(role, _Proc(pid))) for role, pid in (("worker", 1), ("caddy", 2))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert _on_file(system)[1] == {("worker", 1), ("caddy", 2)}


def test_a_failed_write_or_an_unknown_child_never_raises(mocker, system, caplog):
    """#610: logged, and the start goes on; a process that is not our child is never written down."""
    mocker.patch.object(cr.record_file, "write", side_effect=PermissionError("no"))
    cr.bind(cr.ChildrenRecord(system))
    cr.note("worker", _Proc(1))
    assert [e.pid for e in cr.current().listed()] == [1]

    cr.psutil.Process.return_value.ppid.return_value = 1
    cr.note("worker", _Proc(2))

    assert [e.pid for e in cr.current().listed()] == [1]
    assert "could not be written" in caplog.text and "not a child" in caplog.text


def test_without_a_bound_record_nothing_is_written(system):
    """#610: a command that does not take the lock never touches the record."""
    cr.note("worker", _Proc(1))
    cr.prune()
    cr.close()

    assert not rf.record_path(system).exists()
