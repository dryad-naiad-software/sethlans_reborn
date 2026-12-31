# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.web_shutdown` and how a stop uses it (#887)."""

from __future__ import annotations

import subprocess

import pytest

from launcher import cascade, child_stop, health_probe, quit_state, starting, web_shutdown
from tests.unit.launcher._loop_fakes import FakeProc, make_ctx


def test_only_the_running_managers_own_file_is_a_quit(tmp_path):
    """#887: what an earlier launcher left is deleted and means nothing; the new file does."""
    old = web_shutdown.new_request_file(tmp_path)
    old.touch()
    web_shutdown.reset_for_tests()  # another launcher starts
    current = web_shutdown.new_request_file(tmp_path)
    web_shutdown.observe()
    assert not old.exists() and not quit_state.quit_requested()

    old.touch()
    web_shutdown.observe()
    assert not quit_state.quit_requested()

    current.touch()
    web_shutdown.observe()
    assert quit_state.quit_requested()


def test_a_shutdown_asked_while_a_restart_ends_the_manager_is_seen_before_the_next_start(tmp_path):
    """#887: the file came after the stop for the restart had looked; the next start must not delete it unread."""
    web_shutdown.new_request_file(tmp_path).touch()

    web_shutdown.new_request_file(tmp_path)

    assert quit_state.quit_requested()


@pytest.fixture
def manager(mocker, tmp_path):
    """A running manager that ends once its request file is gone, or when it is terminated."""
    proc = mocker.MagicMock(spec=subprocess.Popen, pid=1)
    request_file = web_shutdown.new_request_file(tmp_path)
    web_shutdown.mark_manager(proc, request_file)
    proc.request_file = request_file
    proc.poll.return_value = None
    proc.wait.return_value = 0
    return proc


def test_the_worker_stops_first_and_then_the_manager_is_let_go(mocker, manager):
    """#887: the manager still serves while the worker hands its render back; it is never terminated."""
    manager.request_file.touch()
    worker = mocker.MagicMock(spec=subprocess.Popen, pid=2)
    worker.poll.return_value = None
    served = []
    worker.wait.side_effect = lambda timeout=None: served.append(manager.request_file.exists()) or 0

    cascade.cascade_quit(worker, manager, None)

    assert served == [True] and not manager.request_file.exists()
    manager.terminate.assert_not_called()


@pytest.mark.parametrize("asked", [True, False], ids=["shut-down-too", "restart-only"])
def test_a_shutdown_asked_just_before_a_tray_restart_is_a_quit(manager, asked):
    """#887: the restart stops the manager; the shutdown asked in the web app wins, and nothing else quits."""
    if asked:
        manager.request_file.touch()

    child_stop.request_stop(manager)

    assert quit_state.quit_requested() is asked
    assert manager.terminate.called is not asked


def test_a_manager_shut_down_while_sethlans_starts_is_a_quit(mocker, tmp_path):
    """#887: neither the failure state nor setup, which any other end of the manager leads to there."""
    ctx = make_ctx(tmp_path, manager=FakeProc(code=14))
    mocker.patch.object(starting, "_launch_manager", return_value=None)
    mocker.patch.object(starting, "_serve_manager", return_value=False)

    with pytest.raises(health_probe.QuitRequested):
        starting._start_manager(ctx)

    assert quit_state.quit_requested()
