# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Unit tests for the dev watchdog debouncer (``_DebouncedRestarter``).

#584: no fixed sleeps. The coalescing tests drive a fake ``Timer``
patched into the handler module, so they cannot depend on timing. The
cancel test uses a real timer with a 60 s interval that is never waited
on.
"""

from __future__ import annotations

import threading
import types

import pytest

from sethlans_manager import dev_watchdog_handler as dwh

DEBOUNCE = 0.5


class _FakeTimer:
    """Records what the debouncer asks of a ``threading.Timer``."""

    made: list = []  # replaced per test by the ``fake_timers`` fixture

    def __init__(self, interval, function, args=()):
        self.interval = interval
        # Bind the args so tests can call ``timer.function()`` as the
        # real Timer would on expiry.
        self.function = lambda: function(*args)
        self.started = False
        self.cancelled = False
        self.daemon = False
        type(self).made.append(self)

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True


@pytest.fixture
def fake_timers(monkeypatch):
    """Patch a fake Timer into the module; return the list of timers made."""
    made: list[_FakeTimer] = []
    timer_cls = type("_Timer", (_FakeTimer,), {"made": made})
    monkeypatch.setattr(
        dwh, "threading",
        types.SimpleNamespace(Timer=timer_cls, Lock=threading.Lock),
    )
    return made


def _burst(restarter, count):
    for _ in range(count):
        restarter.schedule()


class TestDebouncedRestarter:

    def test_burst_coalesces_to_single_restart(self, fake_timers):
        """10 events in a burst collapse to exactly 1 restart (spec FR
        line 668; #584)."""
        fired: list[int] = []
        restarter = dwh._DebouncedRestarter(
            callback=lambda: fired.append(1), debounce_seconds=DEBOUNCE,
        )
        _burst(restarter, 10)

        assert len(fake_timers) == 10
        assert all(t.cancelled for t in fake_timers[:9])
        last = fake_timers[-1]
        assert last.started and not last.cancelled
        assert last.interval == DEBOUNCE
        assert fired == []

        last.function()

        assert fired == [1]
        # Deterministic here: the fake timer is the only one involved.
        assert restarter._timer is None

    def test_long_burst_spanning_multiple_windows(self, fake_timers):
        """Two bursts with the window elapsing between them fire one
        restart each (spec FR line 668; #584)."""
        fired: list[int] = []
        restarter = dwh._DebouncedRestarter(
            callback=lambda: fired.append(1), debounce_seconds=DEBOUNCE,
        )
        _burst(restarter, 5)
        fake_timers[-1].function()
        assert fired == [1]
        assert restarter._timer is None

        _burst(restarter, 5)
        assert len(fake_timers) == 10
        assert all(t.cancelled for t in fake_timers[5:9])
        fake_timers[-1].function()

        assert fired == [1, 1]
        assert restarter._timer is None

    def test_cancel_drops_pending_restart(self):
        """A cancelled restart never fires (#584: a 60 s real timer is
        never waited on, so cancelling cannot lose a race)."""
        fired: list[int] = []
        restarter = dwh._DebouncedRestarter(
            callback=lambda: fired.append(1), debounce_seconds=60,
        )
        try:
            restarter.schedule()
            timer = restarter._timer
            assert timer is not None
            restarter.cancel()
            assert restarter._timer is None
            assert timer.finished.is_set()
            assert fired == []
        finally:
            restarter.cancel()


class TestSupersededFire:

    def _two_timers(self, fake_timers):
        fired: list[int] = []
        restarter = dwh._DebouncedRestarter(
            callback=lambda: fired.append(1), debounce_seconds=DEBOUNCE,
        )
        restarter.schedule()
        restarter.schedule()
        a, b = fake_timers
        assert a.cancelled and not b.cancelled
        return restarter, fired, a, b

    def test_late_fire_of_superseded_timer_keeps_newer_one(self, fake_timers):
        """#585: a timer already firing when schedule() replaced it must
        not call back or clear the newer pending timer."""
        restarter, fired, a, b = self._two_timers(fake_timers)

        a.function()

        assert fired == []
        assert restarter._generation == 2 and restarter._timer is not None

        b.function()

        assert fired == [1]
        assert restarter._timer is None

    def test_cancel_still_reaches_newer_timer_after_superseded_fire(
            self, fake_timers):
        """#585: after a superseded fire, cancel() still cancels the
        newer timer (it was not orphaned)."""
        restarter, fired, a, b = self._two_timers(fake_timers)

        a.function()
        restarter.cancel()

        assert b.cancelled
        assert restarter._timer is None
        assert fired == []

    def test_fire_after_cancel_does_nothing(self, fake_timers):
        """#585: a fire landing after cancel() (empty slot) returns
        without calling back."""
        fired: list[int] = []
        restarter = dwh._DebouncedRestarter(
            callback=lambda: fired.append(1), debounce_seconds=DEBOUNCE,
        )
        restarter.schedule()
        restarter.cancel()

        fake_timers[0].function()

        assert fired == []
        assert restarter._timer is None
