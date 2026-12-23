# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.child_stop` and its callers' order (issue #250)."""

from __future__ import annotations

import subprocess

import pytest

from launcher import cascade, child_stop, components, loop_context

pytestmark = pytest.mark.usefixtures("fake_tree")


@pytest.fixture
def fake_tree(mocker):
    """psutil as seen for the worker's pid: one Blender under it. Returns the event list."""
    events = []
    blender = mocker.Mock(pid=2)
    blender.create_time.return_value = 2.0
    blender.children.return_value = []
    blender.kill.side_effect = lambda: events.append("kill blender")
    parent = mocker.patch("psutil.Process").return_value
    parent.create_time.return_value = 1.0
    parent.children.return_value = [blender]
    parent.suspend.side_effect = lambda: events.append("suspend")
    return events


def _worker(mocker, events, stop_file, exits):
    proc = mocker.MagicMock(spec=subprocess.Popen)
    proc.pid = 1
    proc.poll.return_value = None
    proc.terminate.side_effect = lambda: events.append("terminate")
    proc.kill.side_effect = lambda: events.append("kill worker")

    def _wait(timeout=None):
        events.append("asked" if stop_file is not None and stop_file.exists() else "wait")
        if not exits and "kill worker" not in events:
            raise subprocess.TimeoutExpired("worker", timeout)
        return 0

    proc.wait.side_effect = _wait
    child_stop.mark_worker(proc, stop_file)
    return proc


def test_windows_worker_is_asked_by_its_stop_file_and_not_killed(mocker, tmp_path, fake_tree):
    """#250: the request is the file, never terminate() (a hard kill on Windows); no kill after a clean exit."""
    proc = _worker(mocker, fake_tree, tmp_path / "worker.stop", exits=True)

    cascade.cascade_quit(proc, None, None)

    assert fake_tree == ["asked"]


@pytest.mark.parametrize("use_file, first", [(True, []), (False, ["terminate"])], ids=["windows", "posix"])
def test_worker_still_running_after_the_grace_loses_its_whole_tree(mocker, tmp_path, fake_tree, use_file, first):
    """#250: ask first; only after the grace kill the worker and then Blender under it."""
    mocker.patch.object(cascade, "WORKER_GRACE_SECONDS", 0.0)
    proc = _worker(mocker, fake_tree, tmp_path / "worker.stop" if use_file else None, exits=False)

    cascade.cascade_quit(proc, None, None)

    assert [e for e in fake_tree if e not in ("wait", "asked")] == [*first, "suspend", "kill worker", "kill blender"]


def test_second_quit_kills_the_workers_tree(mocker, tmp_path, fake_tree):
    """#250: the immediate kill of a second Quit takes Blender too."""
    proc = _worker(mocker, fake_tree, tmp_path / "worker.stop", exits=False)

    cascade.emergency_kill_all(proc, None, None)

    assert fake_tree == ["suspend", "kill worker", "kill blender"]


def test_another_child_is_terminated_and_keeps_its_tree(mocker, fake_tree):
    """#250: only the worker's tree is killed (the tray may have opened the user's programs)."""
    proc = mocker.MagicMock(spec=subprocess.Popen)

    child_stop.request_stop(proc)
    child_stop.kill(proc)

    proc.terminate.assert_called_once_with()
    proc.kill.assert_called_once_with()
    assert fake_tree == []


def test_start_worker_names_a_fresh_stop_file_on_windows(mocker, tmp_path):
    """#250: a request left from an earlier run is removed, and the worker is told the path."""
    mocker.patch.object(child_stop, "USE_STOP_FILE", True)
    stale = tmp_path / "worker.stop"
    stale.touch()
    start = mocker.patch.object(components, "start_component")

    proc = components.start_worker(tmp_path / "worker-start.log")

    assert not stale.exists()
    assert start.call_args.kwargs["extra_env"]["SETHLANS_WORKER_STOP_FILE"] == str(stale)
    child_stop.request_stop(proc)
    assert stale.exists()


def test_the_worker_is_suspended_before_its_children_are_listed(mocker, fake_tree):
    """#250: suspended first, so no Blender starts between the listing and the kill."""
    parent = mocker.patch("psutil.Process").return_value
    parent.suspend.side_effect = lambda: fake_tree.append("suspend")
    parent.children.side_effect = lambda: fake_tree.append("list") or []
    proc = mocker.MagicMock(spec=subprocess.Popen)
    proc.pid = 1

    child_stop.kill_tree(proc)

    assert fake_tree == ["suspend", "list"]


def test_a_stop_request_that_fails_kills_the_tree_without_waiting_the_grace(mocker, tmp_path, fake_tree):
    """#250: end_process whose stop file cannot be written kills at once."""
    proc = _worker(mocker, fake_tree, tmp_path / "missing" / "worker.stop", exits=False)

    loop_context.end_process(proc, 30.0)

    assert fake_tree == ["wait", "suspend", "kill worker", "kill blender", "wait"]
    assert proc.wait.call_args_list[0].kwargs == {"timeout": 0}
