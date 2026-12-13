# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker management WM-AL-2: the watch's switch, its start and stop, and that a
tick failing does not end the thread.  The database is never touched: the tick
is replaced by a stub that signals an event (no sleeps).
"""

import threading

import pytest

from workers.services import worker_watch, worker_watch_state


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv(worker_watch.SWITCH_ENV, raising=False)
    worker_watch.reset_for_tests()
    yield
    worker_watch.reset_for_tests()


@pytest.mark.parametrize('value, expected', [
    (None, False),  # off under pytest unless a test turns it on
    ('1', True), ('0', False), (' No ', False),
])
def test_the_switch(monkeypatch, value, expected):
    if value is not None:
        monkeypatch.setenv(worker_watch.SWITCH_ENV, value)
    assert worker_watch.watch_enabled() is expected


def test_off_it_does_not_start_and_records_no_start_time():
    assert worker_watch.start() is False
    assert worker_watch_state.watch_started_at() is None


def test_on_it_starts_once_ticks_and_stops(monkeypatch):
    monkeypatch.setenv(worker_watch.SWITCH_ENV, '1')
    ticked = threading.Event()
    monkeypatch.setattr(worker_watch, 'run_once', lambda **kw: ticked.set())
    monkeypatch.setattr(worker_watch, 'close_old_connections', lambda: None)
    monkeypatch.setattr(worker_watch.connections, 'close_all', lambda: None)

    assert worker_watch.start() is True
    assert worker_watch.start() is False
    assert ticked.wait(5)
    assert worker_watch_state.watch_started_at() is not None
    thread = worker_watch._state['thread']
    assert thread.daemon and thread.name == worker_watch.THREAD_NAME

    worker_watch.stop(join_timeout=5)
    assert not thread.is_alive()


def test_each_start_gets_its_own_stop_event(monkeypatch):
    """A late stop() of an old thread must not reach a newer one (a fresh event per start)."""
    monkeypatch.setenv(worker_watch.SWITCH_ENV, '1')
    monkeypatch.setattr(worker_watch, 'run_once', lambda **kw: None)
    monkeypatch.setattr(worker_watch, 'close_old_connections', lambda: None)
    monkeypatch.setattr(worker_watch.connections, 'close_all', lambda: None)
    worker_watch.start()
    first = worker_watch._state['stop']
    worker_watch.reset_for_tests()
    monkeypatch.setenv(worker_watch.SWITCH_ENV, '1')
    worker_watch.start()
    assert worker_watch._state['stop'] is not first
    assert first.is_set() and not worker_watch._state['stop'].is_set()
    worker_watch.stop(join_timeout=5)


def test_a_failing_tick_does_not_end_the_thread(monkeypatch):
    monkeypatch.setenv(worker_watch.SWITCH_ENV, '1')
    ticks = []
    second = threading.Event()

    def tick(**kw):
        ticks.append(1)
        if len(ticks) == 1:
            raise RuntimeError('boom')
        second.set()
    monkeypatch.setattr(worker_watch, 'run_once', tick)
    monkeypatch.setattr(worker_watch, 'TICK_SECONDS', 0)
    monkeypatch.setattr(worker_watch, 'close_old_connections', lambda: None)
    monkeypatch.setattr(worker_watch.connections, 'close_all', lambda: None)

    worker_watch.start()
    assert second.wait(5)
    worker_watch.stop(join_timeout=5)


def test_the_connections_close_when_the_thread_exits(monkeypatch):
    monkeypatch.setenv(worker_watch.SWITCH_ENV, '1')
    closed = threading.Event()
    monkeypatch.setattr(worker_watch, 'run_once', lambda **kw: None)
    monkeypatch.setattr(worker_watch, 'close_old_connections', lambda: None)
    monkeypatch.setattr(worker_watch.connections, 'close_all', closed.set)
    worker_watch.start()
    worker_watch.stop(join_timeout=5)
    assert closed.wait(5)


def test_a_step_that_raises_does_not_stop_the_other_steps(monkeypatch):
    calls = []
    monkeypatch.setattr(worker_watch, '_check_offline', lambda now, stop=None: (_ for _ in ()).throw(RuntimeError('boom')))
    monkeypatch.setattr(worker_watch.worker_watch_cleanup, 'take_back_from_disabled', lambda stop: calls.append('safety'))
    monkeypatch.setattr(worker_watch.worker_watch_cleanup, 'remove_stale_pending', lambda now, stop: calls.append('pending'))
    monkeypatch.setattr(worker_watch.worker_watch_cleanup, 'prune_notifications', lambda: calls.append('prune'))
    worker_watch.run_once()
    assert calls == ['safety', 'pending', 'prune']
