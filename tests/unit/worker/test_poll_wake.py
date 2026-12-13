# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Re-poll at once: the wake event, the pass floor, the burst counter and the heartbeat clock (RP-1, RP-2, RP-4 to RP-6).

``poll_wake`` on its own with an injected clock and Events with bounded waits. No sleep.
"""
import signal
import threading
import types
from unittest import mock

import pytest

from sethlans_worker_agent import agent_shutdown, poll_wake
from sethlans_worker_agent.web_ui import wsgi_app


@pytest.fixture
def clock(monkeypatch):
    """The module clock, set by the test."""
    now = types.SimpleNamespace(t=100.0)
    monkeypatch.setattr(poll_wake, '_clock', lambda: now.t)
    return now


@pytest.fixture
def stop():
    """A shutdown event that is not set."""
    return threading.Event()


@pytest.fixture
def waiter(stop):
    """Start a thread blocked in a long ``poll_wake.wait``; any waiter left over is woken and joined at the end."""
    threads = []

    def start():
        result = []
        thread = threading.Thread(target=lambda: result.append(poll_wake.wait(60, stop)), daemon=True)
        thread.start()
        threads.append(thread)
        return thread, result

    yield start
    poll_wake.wake()
    for thread in threads:
        thread.join(5)


def test_wake_ends_the_wait_at_once_and_a_timeout_returns_false(stop):
    """RP-1: ``wake`` makes ``wait`` return True with no wait, and the event is clear afterwards; a wait that
    times out returns False."""
    poll_wake.wake()
    assert poll_wake.wait(60, stop) is True
    assert poll_wake._event.is_set() is False
    assert poll_wake.wait(0, stop) is False


def test_request_shutdown_ends_a_waiting_loop(monkeypatch, stop, waiter):
    """RP-2: ``request_shutdown`` sets the shutdown event and wakes the loop's wait."""
    event = threading.Event()
    monkeypatch.setattr(agent_shutdown, '_shutdown_event', event)
    thread, result = waiter()

    agent_shutdown.request_shutdown()
    thread.join(5)

    assert not thread.is_alive() and result == [True]
    assert event.is_set()


def test_the_signal_handler_starts_the_shutdown_thread_that_wakes_the_loop(monkeypatch, waiter):
    """RP-2: the handler runs on the loop's thread, so it only starts the ``shutdown-request`` daemon thread;
    that thread sets the event and ends a waiting loop."""
    event = threading.Event()
    monkeypatch.setattr(agent_shutdown, '_shutdown_event', event)
    thread, result = waiter()
    started = []

    class Recording(threading.Thread):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            started.append(self)

    with monkeypatch.context() as scoped:
        scoped.setattr(agent_shutdown.threading, 'Thread', Recording)
        agent_shutdown._shutdown_handler(signal.SIGINT, None)
    started[0].join(5)
    thread.join(5)

    assert [(t.name, t.daemon) for t in started] == [('shutdown-request', True)]
    assert not thread.is_alive() and result == [True]
    assert event.is_set()


def test_the_web_ui_shutdown_ends_a_waiting_loop(waiter):
    """RP-2: the worker page's shutdown action sets the event it is given and wakes the loop's wait."""
    event = threading.Event()
    thread, result = waiter()

    response = wsgi_app._handle_shutdown(mock.Mock(), event)
    thread.join(5)

    assert response is not None
    assert not thread.is_alive() and result == [True]
    assert event.is_set()


@pytest.mark.parametrize('total, passes', [(0, 1), (2, 3), (20, 8)], ids=['no-slots', 'two-slots', 'capped-at-8'])
def test_the_burst_runs_total_plus_one_passes_capped_then_starts_over(total, passes):
    """RP-4: after a claim at most ``total + 1`` passes follow with no wait, never more than 8; the next gets the
    normal wait once and the counter starts over."""
    first = [poll_wake.burst_next(total) for _ in range(passes + 1)]
    assert first == [True] * passes + [False]
    assert poll_wake.burst_next(total) is True


def test_a_wake_during_a_pass_is_not_lost(stop):
    """RP-5: ``wait`` clears the event as it returns; a wake set while the pass runs ends the next wait."""
    assert poll_wake.wait(0, stop) is False
    poll_wake.wake()  # a slot freed after the clear, before the pass's poll
    assert poll_wake.wait(60, stop) is True


def test_the_floor_counts_from_the_last_poll_start_and_holds_for_the_rest(clock):
    """RP-5: no poll starts sooner than 0.5 s after the previous one; the hold is ``stop.wait`` with the rest of it.
    The later of two stamps counts; with no poll started yet there is no floor; exactly 0.5 s needs no hold."""
    stop = mock.Mock()
    poll_wake.wait(0, stop)
    stop.wait.assert_not_called()  # no poll started yet

    poll_wake.mark_poll_start()
    clock.t += 0.2
    poll_wake.mark_poll_start()
    clock.t += 0.1
    poll_wake.wake()
    poll_wake.wait(60, stop)
    stop.wait.assert_called_once_with(pytest.approx(0.4))

    stop.wait.reset_mock()
    clock.t += 0.5 - 0.1
    poll_wake.wait(0, stop)
    stop.wait.assert_not_called()


def test_a_wake_during_the_floor_hold_is_absorbed(clock):
    """RP-5: a wake that arrives while the floor holds the pass back is cleared with it; the next wait times out."""
    stop = mock.Mock()
    stop.wait.side_effect = lambda remaining: poll_wake.wake()
    poll_wake.mark_poll_start()
    clock.t += 0.1
    poll_wake.wake()
    poll_wake.wait(60, stop)
    assert poll_wake.wait(0, stop) is False


def test_a_stop_ends_the_floor_hold_early(clock):
    """RP-5: the hold waits on the stop event, so a set stop returns at once."""
    stop = threading.Event()
    stop.set()
    poll_wake.mark_poll_start()
    clock.t += 0.1
    poll_wake.wake()
    assert poll_wake.wait(60, stop) is True


def test_only_a_wait_that_ran_out_counts_as_timed_out(stop):
    """RP-6: ``last_wait_timed_out`` is False before any wait, after a wake and after a no-wait burst pass, and
    True after a wait that ran out."""
    assert poll_wake.last_wait_timed_out() is False
    poll_wake.wait(0.01, stop)
    assert poll_wake.last_wait_timed_out() is True
    poll_wake.wake()
    poll_wake.wait(60, stop)
    assert poll_wake.last_wait_timed_out() is False
    poll_wake.wait(0.01, stop)
    poll_wake.wait(0, stop)
    assert poll_wake.last_wait_timed_out() is False


def test_heartbeat_is_due_when_none_was_sent_and_after_the_interval(clock):
    """RP-6: due with none sent yet; not due inside the interval; due again exactly at it."""
    assert poll_wake.heartbeat_due(30) is True
    poll_wake.note_heartbeat()
    clock.t += 29.9
    assert poll_wake.heartbeat_due(30) is False
    clock.t += 0.1
    assert poll_wake.heartbeat_due(30) is True
