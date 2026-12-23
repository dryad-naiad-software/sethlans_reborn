# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for ``shared.launcher_watch`` (FR-19c, #610). Real processes: ``test_launcher_gone``."""

import threading

import psutil
import pytest

from shared import launcher_watch
from shared.process_mark import ProcessGone, StartMark

ENV = "SETHLANS_LAUNCHER_PID"
THERE = StartMark(100.0)
OTHER = StartMark(500.0)


@pytest.fixture(autouse=True)
def _no_state(mocker, monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    mocker.patch.object(launcher_watch, "_watch", None)
    mocker.patch.object(launcher_watch, "_polled", None)
    mocker.patch.object(launcher_watch, "_initialized", False)


def _marks(mocker, *answers):
    return mocker.patch.object(launcher_watch.process_mark, "start_mark", side_effect=list(answers))


@pytest.mark.parametrize("raw, pid", [("123", 123), ("", 0), ("nope", 0), ("-4", 0)])
def test_the_pid_is_read_once_and_removed(monkeypatch, raw, pid):
    """#610: nothing a child starts inherits the variable."""
    monkeypatch.setenv(ENV, raw)

    assert launcher_watch.take_pid() == pid
    assert ENV not in launcher_watch.os.environ


def _checks(mocker, *answers):
    _marks(mocker, *answers)
    launcher = launcher_watch.Launcher(7)
    return [launcher.check() for _ in answers[1:]]


@pytest.mark.parametrize("gone", [ProcessGone(), OTHER], ids=["no-process-or-zombie", "reused-pid"])
def test_gone_takes_two_checks_in_a_row(mocker, gone):
    """#610: one "gone" alone, also between two "there", stops nothing."""
    assert _checks(mocker, THERE, gone, THERE, gone, gone) == [False, False, False, True]


@pytest.mark.parametrize("doubt", [psutil.AccessDenied(), OSError("unreadable"), RuntimeError("no psutil")],
                         ids=["denied", "unreadable", "no-psutil"])
def test_doubt_means_it_is_still_there(mocker, doubt):
    """#610: also a doubt between two "gone" answers breaks the row."""
    assert _checks(mocker, THERE, doubt, doubt, ProcessGone(), doubt, ProcessGone()) == [False] * 5


def test_without_a_noted_mark_only_no_process_counts(mocker):
    """#610: a doubt at the start: a mark read later proves nothing."""
    assert _checks(mocker, psutil.AccessDenied(), OTHER, OTHER, ProcessGone(), ProcessGone()) == [
        False, False, False, True]


def test_a_launcher_already_gone_at_the_start_is_found(mocker):
    """#610: it ended between starting the child and the child's start."""
    assert _checks(mocker, ProcessGone(), ProcessGone(), ProcessGone()) == [False, True]


def test_nothing_is_watched_without_the_variable(mocker):
    """#610: a child run from source or in a container; the normal end kills nothing."""
    kill = mocker.patch.object(launcher_watch, "kill_below")

    assert launcher_watch.start(lambda: None, 1.0) is None
    launcher_watch.finish()
    assert launcher_watch.is_launcher_alive() is True
    kill.assert_not_called()


def _watch(mocker, on_gone=lambda: None, hold=None):
    _marks(mocker, THERE)
    return launcher_watch.Watch(launcher_watch.Launcher(7), on_gone, 30.0, hold, 0.01, exit_now=mocker.Mock())


def test_the_limit_is_started_before_the_stop_is_asked(mocker):
    """#610: the limit counts from "gone", also when the stop request itself hangs."""
    order = []
    timer = mocker.patch.object(launcher_watch.threading, "Timer")
    timer.return_value.start.side_effect = lambda: order.append("limit")
    watch = _watch(mocker, on_gone=lambda: order.append("stop"))

    watch.found_gone()

    assert order == ["limit", "stop"]
    timer.assert_called_once_with(30.0, watch.at_limit)


def test_at_the_limit_it_kills_below_and_exits(mocker):
    """#610: ``os._exit`` after what is below was killed."""
    kill = mocker.patch.object(launcher_watch, "kill_below")
    mocker.patch.object(launcher_watch.os, "write")
    watch = _watch(mocker)

    watch.at_limit()

    kill.assert_called_once_with()
    watch._exit_now.assert_called_once_with(1)


def test_the_end_waits_for_held_work_and_keeps_the_hold(mocker):
    """#610: setup mode finishes a write under way, and no other one starts after it."""
    hold = mocker.Mock()
    order = mocker.Mock()
    order.attach_mock(hold.acquire, "acquire")
    order.attach_mock(mocker.patch.object(launcher_watch, "kill_below"), "kill")

    _watch(mocker, hold=hold).end_below()

    assert [call[0] for call in order.mock_calls] == ["acquire", "kill"]
    hold.acquire.assert_called_once_with(timeout=launcher_watch.HOLD_SECONDS)
    hold.release.assert_not_called()


@pytest.mark.parametrize("gone", [True, False])
def test_a_normal_end_kills_below_only_when_the_launcher_was_found_gone(mocker, gone):
    """#610: an ordinary Quit or stop behaves as before."""
    kill = mocker.patch.object(launcher_watch, "kill_below")
    watch = _watch(mocker)
    if gone:
        watch.gone.set()
    mocker.patch.object(launcher_watch, "_watch", watch)

    launcher_watch.finish()

    assert kill.call_count == int(gone)


def test_the_watch_ends_after_it_found_the_launcher_gone(mocker):
    """#610: the thread runs on its own, whatever else is stopping the process."""
    mocker.patch.object(launcher_watch.threading, "Timer")
    asked = threading.Event()
    watch = _watch(mocker, on_gone=asked.set)
    mocker.patch.object(watch._launcher, "check", side_effect=[False, True])

    watch.start()
    watch.join(timeout=5)

    assert asked.is_set() and watch.gone.is_set()


def test_kill_below_lists_all_first_and_goes_past_a_failure(mocker):
    """#610: listed before the first kill; one that cannot be killed does not spare the rest."""
    first, second = mocker.Mock(pid=2), mocker.Mock(pid=3)
    for child in (first, second):
        child.create_time.return_value = 2.0
        child.children.return_value = []
    first.kill.side_effect = psutil.AccessDenied()
    process = mocker.patch.object(psutil, "Process")
    process.return_value.create_time.return_value = 1.0
    process.return_value.children.return_value = [first, second]

    launcher_watch.kill_below()

    process.return_value.children.assert_called_once_with()
    second.kill.assert_called_once_with()


def test_the_tray_poll_ends_after_two_gone_checks_and_never_kills(mocker, monkeypatch):
    """FR-19c, #610: the tray's own polling, with the same rule."""
    monkeypatch.setenv(ENV, "7")
    _marks(mocker, THERE, ProcessGone(), ProcessGone())
    kill = mocker.patch.object(launcher_watch, "kill_below")
    launcher_watch.init()

    assert [launcher_watch.is_launcher_alive() for _ in range(2)] == [True, False]
    assert ENV not in launcher_watch.os.environ
    launcher_watch.finish()
    kill.assert_not_called()
