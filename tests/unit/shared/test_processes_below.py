# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The processes listed below a root before they are killed (#610)."""
import psutil
import pytest

from shared.processes_below import processes_below


class _Proc:
    def __init__(self, pid, born, *children):
        self.pid, self._born, self._children = pid, born, list(children)

    def create_time(self):
        if isinstance(self._born, Exception):
            raise self._born
        return self._born

    def children(self):
        return self._children


def test_a_stranger_whose_dead_parents_pid_was_reused_is_not_listed():
    """#610: the stranger is younger than the root but older than the process that now has its
    dead parent's PID; comparing with the root alone would list it, and what is below it."""
    theirs = _Proc(4, 30.0)
    stranger = _Proc(3, 20.0, theirs)
    reused = _Proc(2, 25.0, stranger)
    own = _Proc(5, 26.0)
    root = _Proc(1, 10.0, reused, own)

    assert sorted(proc.pid for proc in processes_below(root)) == [2, 5]


@pytest.mark.parametrize("doubt", [psutil.AccessDenied(), psutil.NoSuchProcess(2)], ids=["denied", "gone"])
def test_a_process_in_doubt_is_not_listed_nor_anything_below_it(doubt):
    """#610: no create time, no listing; a cycle from a reused PID ends."""
    root = _Proc(1, 10.0)
    child = _Proc(3, 11.0, root)
    root._children = [_Proc(2, doubt, _Proc(4, 12.0)), child]

    assert processes_below(root) == [child]
