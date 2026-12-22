# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Stop against a Caddy spawn in the supervisor (issue #624); spawn is mocked."""

from __future__ import annotations

import threading
from unittest.mock import patch

import pytest

from shared.caddy_supervisor import supervisor as sup_mod
from tests.unit.worker._caddy_supervisor_helpers import (
    FakeProc, make_supervisor, make_worker_tree,
)


class _ContendedLock:
    """A lock that calls ``on_contended`` before blocking on a held lock."""

    def __init__(self, on_contended):
        self._lock = threading.Lock()
        self._on_contended = on_contended

    def __enter__(self):
        if self._lock.locked():
            self._on_contended()
        self._lock.acquire()

    def __exit__(self, *exc):
        self._lock.release()


@pytest.fixture
def supervisor(tmp_path):
    with patch.object(sup_mod, 'WATCHDOG_POLL_SECONDS', 0.01), \
            patch.object(sup_mod, 'RESTART_BACKOFF_SECONDS', 0.02):
        yield make_supervisor(make_worker_tree(tmp_path))


def test_stop_during_crash_restart_spawn_stops_the_new_caddy(supervisor):
    """#624: a Caddy the watchdog is starting is seen and stopped by stop()."""
    entered, release = threading.Event(), threading.Event()
    replacement = FakeProc()

    def spawn(*args, **kwargs):
        if not entered.is_set() and supervisor._process is not None:
            entered.set()
            release.wait(2.0)
            return replacement
        return FakeProc(exit_code=1)

    def graceful_stop(proc):
        proc.set_exit(0)
        proc.signalled.append('stop')

    supervisor._process_lock = _ContendedLock(release.set)
    with patch.object(sup_mod._proc, 'spawn', side_effect=spawn), \
            patch.object(sup_mod._proc, 'signal_graceful_stop', side_effect=graceful_stop):
        supervisor.start()
        assert entered.wait(2.0)
        watchdog = supervisor._watchdog_thread
        join = watchdog.join
        # A stop() that does not wait for the spawn reaches the join first.
        watchdog.join = lambda timeout=None: (release.set(), join(timeout))
        supervisor.stop(timeout=0.1)

    assert replacement.signalled == ['stop']
    assert not watchdog.is_alive()


def test_stop_after_the_backoff_wait_spawns_nothing(supervisor):
    """#624: a stop that lands just after the backoff wait prevents the restart."""
    def first_spawn(*args, **kwargs):
        # The watchdog has not started yet: hook the stop event it will wait on.
        event = supervisor._shutdown_event
        wait = event.wait

        def wait_then_stop(timeout=None):
            if timeout == sup_mod.RESTART_BACKOFF_SECONDS:
                event.set()
                return False
            return wait(timeout)

        event.wait = wait_then_stop
        return FakeProc(exit_code=1)

    with patch.object(sup_mod._proc, 'spawn', side_effect=first_spawn) as spawn:
        supervisor.start()
        supervisor._watchdog_thread.join(2.0)

    assert not supervisor._watchdog_thread.is_alive()
    spawn.assert_called_once()


def test_stop_before_the_first_spawn_wins(supervisor):
    """#624: a stop during start(), before the spawn, leaves nothing running."""
    render = supervisor._caddyfile_renderer

    def render_then_stop(**kwargs):
        supervisor.stop()
        return render(**kwargs)

    supervisor._caddyfile_renderer = render_then_stop
    with patch.object(sup_mod._proc, 'spawn') as spawn:
        supervisor.start()

    spawn.assert_not_called()
    assert supervisor._watchdog_thread is None


def test_restart_starts_again_and_the_old_stop_stays_set(supervisor):
    """#624: restart() spawns again without reviving the previous watchdog."""
    with patch.object(sup_mod._proc, 'spawn', side_effect=lambda *a, **k: FakeProc()), \
            patch.object(sup_mod._proc, 'signal_graceful_stop', side_effect=lambda p: p.set_exit(0)):
        supervisor.start()
        first_event = supervisor._shutdown_event
        supervisor.restart(timeout=0.1)
        assert supervisor.is_running()
        assert first_event.is_set()
        supervisor.stop(timeout=0.1)
