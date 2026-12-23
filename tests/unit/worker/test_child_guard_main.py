# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The guard process of the macOS worker (#640): what it reads, and what it kills at end-of-file."""
import os
import runpy
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from sethlans_worker_agent import child_guard, child_guard_main
from shared.process_mark import ProcessGone, StartMark

RUN_WORKER = Path(child_guard.__file__).resolve().parents[1] / 'run_worker.py'
MARK = StartMark(5.0)


def _marks(mocker, *answers):
    """``start_mark`` answers: a dict by PID, or one answer per call."""
    def look(answer):
        if isinstance(answer, Exception):
            raise answer
        return answer

    by_pid = answers[0] if isinstance(answers[0], dict) else None
    queue = list(answers)
    mocker.patch.object(child_guard_main.process_mark, 'start_mark',
                        side_effect=lambda pid: look(by_pid.get(pid, ProcessGone(pid)) if by_pid is not None
                                                     else queue.pop(0)))


def _line(pid, started=5.0):
    return b'{"pid": %d, "started": %.1f, "boot_id": ""}\n' % (pid, started)


def test_unreadable_lines_are_skipped_and_ended_children_dropped(mocker):
    """#640: a bad line never stops the reading; each line drops the entries whose process is gone."""
    _marks(mocker, {1: PermissionError('doubt'), 3: StartMark(99.0), 4: MARK})
    read_fd, write_fd = os.pipe()
    junk = b'junk\n{}\n[1]\n{"pid": -1, "started": 1, "boot_id": ""}\n\xff\xfe\n'
    os.write(write_fd, _line(1) + junk + _line(2) + _line(3) + _line(4) + _line(5) + b'{"pid": 6, "sta')
    os.close(write_fd)
    try:
        children = child_guard_main.read_children(read_fd)
    finally:
        os.close(read_fd)

    # 2 is gone and 3's PID names another process by now; 1 is a doubt and stays.
    assert children == {1: MARK, 4: MARK, 5: MARK}


def test_a_pipe_that_cannot_be_read_kills_nothing(mocker):
    """#640: only end-of-file means that the worker has ended."""
    mocker.patch.object(child_guard_main.signal, 'signal')
    mocker.patch.object(child_guard_main.os, 'read', side_effect=OSError('broken'))
    end = mocker.patch.object(child_guard_main, 'end')

    assert child_guard_main.main() == 1
    end.assert_not_called()


def test_at_end_of_file_every_child_is_ended_with_the_stop_signals_ignored(mocker):
    """#640: a hangup or a stop by program name must not end the guard first."""
    ignore = mocker.patch.object(child_guard_main.signal, 'signal')
    mocker.patch.object(child_guard_main, 'read_children', return_value={1: MARK, 2: MARK})
    end = mocker.patch.object(child_guard_main, 'end')

    assert child_guard_main.main() == 0
    assert [c.args for c in end.call_args_list] == [(1, MARK), (2, MARK)]
    signals = child_guard_main.signal
    wanted = [getattr(signals, name) for name in ('SIGINT', 'SIGTERM', 'SIGHUP') if hasattr(signals, name)]
    assert [c.args for c in ignore.call_args_list] == [(number, signals.SIG_IGN) for number in wanted]


@pytest.fixture
def tree(mocker):
    root, child = MagicMock(), MagicMock()
    mocker.patch.object(child_guard_main.psutil, 'Process', return_value=root)
    mocker.patch.object(child_guard_main, 'processes_below', return_value=[child])
    return root, child


def test_the_same_process_is_killed_with_what_is_below_it(mocker, tree):
    """#640: an error on one kill never stops the others."""
    _marks(mocker, MARK, MARK)
    tree[0].kill.side_effect = PermissionError('refused')
    child_guard_main.end(1, MARK)

    tree[0].kill.assert_called_once_with()
    tree[1].kill.assert_called_once_with()


@pytest.mark.parametrize('answers', [
    [StartMark(50.0)], [PermissionError('doubt')], [ProcessGone(1)],
    [MARK, StartMark(50.0)], [MARK, PermissionError('doubt')],
], ids=['changed', 'doubt', 'gone', 'changed-after-listing', 'doubt-after-listing'])
def test_a_changed_mark_or_a_doubt_is_not_touched(mocker, tree, answers):
    """#640: only what still is the same process is killed."""
    _marks(mocker, *answers)
    child_guard_main.end(1, MARK)

    tree[0].kill.assert_not_called()
    tree[1].kill.assert_not_called()


def test_the_flag_is_handled_before_anything_else_the_worker_does(mocker, monkeypatch):
    """#640: the guard runs none of the worker's start."""
    main = mocker.patch.object(child_guard_main, 'main', return_value=7)
    # Ends the run where the worker's own start begins: a flag not handled must not start a real worker here.
    owner = mocker.patch('shared.default_owner.use_token_user_as_default_owner', side_effect=SystemExit('started'))
    monkeypatch.setattr(sys, 'argv', [str(RUN_WORKER), child_guard.FLAG])
    monkeypatch.setattr(sys, 'path', list(sys.path))

    with pytest.raises(SystemExit) as exit_:
        runpy.run_path(str(RUN_WORKER), run_name='__main__')

    assert exit_.value.code == 7
    main.assert_called_once_with()
    owner.assert_not_called()
