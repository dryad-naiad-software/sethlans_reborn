# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Unit tests for ``launcher/cascade.py`` (tray spec FR-21)."""

from __future__ import annotations

import subprocess

import pytest

from launcher import cascade
from launcher.cascade import (
    cascade_quit,
    emergency_kill_all,
)
from shared import polled_wait


def _mock_proc(mocker, alive=True, raise_on_wait=False, wait_side=None):
    proc = mocker.MagicMock(spec=subprocess.Popen)
    # poll() returns None while alive, exit code when dead.
    proc.poll.return_value = None if alive else 0
    if wait_side is not None:
        proc.wait.side_effect = wait_side
    elif raise_on_wait:
        proc.wait.side_effect = subprocess.TimeoutExpired(cmd="x", timeout=1)
    else:
        proc.wait.return_value = 0
    proc.pid = 100
    return proc


@pytest.fixture
def clock(mocker):
    """Fake the monotonic clock of ``cascade`` and its waits; only a hung process advances it."""
    now = [0.0]
    for module in (cascade, polled_wait):
        mocker.patch.object(module, "time", spec=["monotonic"]).monotonic.side_effect = lambda: now[0]
    return now


def _hung_proc(mocker, clock, pid):
    """A process that ignores SIGTERM and dies only under SIGKILL."""
    proc = mocker.MagicMock(spec=subprocess.Popen)
    proc.pid = pid
    proc.poll.return_value = None
    proc.killed_at = None

    def _kill():
        proc.killed_at = clock[0]
        proc.poll.return_value = -9

    def _wait(timeout=None):
        if proc.killed_at is not None:
            return -9
        clock[0] += timeout
        raise subprocess.TimeoutExpired(cmd="x", timeout=timeout)

    proc.kill.side_effect = _kill
    proc.wait.side_effect = _wait
    return proc


# ------------------------------------------------------------------
# cascade_quit (target="all")
# ------------------------------------------------------------------

class TestCascadeQuitAll:

    def test_terminates_in_order_worker_manager_tray(self, mocker):
        calls = []

        def _term_track(name):
            def _side():
                calls.append(name)
            return _side

        worker = _mock_proc(mocker)
        manager = _mock_proc(mocker)
        tray = _mock_proc(mocker)
        worker.terminate.side_effect = _term_track("worker")
        manager.terminate.side_effect = _term_track("manager")
        tray.terminate.side_effect = _term_track("tray")

        cascade_quit(worker, manager, tray)

        assert calls == ["worker", "manager", "tray"]

    def test_dead_subprocess_is_skipped(self, mocker):
        worker = _mock_proc(mocker, alive=False)
        cascade._terminate_with_grace(worker, "worker", 1.0)
        worker.terminate.assert_not_called()

    def test_none_subprocess_is_skipped(self):
        # Should not raise.
        cascade._terminate_with_grace(None, "nobody", 1.0)

    def test_timeout_escalates_to_sigkill(self, mocker, clock):
        proc = _hung_proc(mocker, clock, pid=1)
        cascade._terminate_with_grace(proc, "manager", 3.0)
        proc.kill.assert_called_once()


# ------------------------------------------------------------------
# emergency_kill_all (second-click escalation)
# ------------------------------------------------------------------

class TestEmergencyKillAll:

    def test_sigkills_all_alive_procs(self, mocker):
        worker = _mock_proc(mocker)
        manager = _mock_proc(mocker)
        tray = _mock_proc(mocker)
        emergency_kill_all(worker, manager, tray)
        worker.kill.assert_called_once()
        manager.kill.assert_called_once()
        tray.kill.assert_called_once()

    def test_dead_procs_skipped(self, mocker):
        worker = _mock_proc(mocker, alive=False)
        manager = _mock_proc(mocker)
        emergency_kill_all(worker, manager, None)
        worker.kill.assert_not_called()
        manager.kill.assert_called_once()

    def test_kill_oserror_does_not_raise(self, mocker):
        proc = _mock_proc(mocker)
        proc.kill.side_effect = OSError("boom")
        # Must not propagate.
        emergency_kill_all(proc, None, None)


# ------------------------------------------------------------------
# Grace constants match spec
# ------------------------------------------------------------------

class TestSpecConstants:

    def test_worker_grace_30s(self):
        assert cascade.WORKER_GRACE_SECONDS == 30.0

    def test_manager_grace_3s(self):
        assert cascade.MANAGER_GRACE_SECONDS == 3.0

    def test_tray_grace_2s(self):
        assert cascade.TRAY_GRACE_SECONDS == 2.0


# ------------------------------------------------------------------
# Second-quit-during-cascade (Fix C / issue #79)
# ------------------------------------------------------------------

class TestSecondQuitDuringCascade:

    def test_no_second_quit_normal_cascade_exits_cleanly(self, mocker):
        # Process exits immediately on wait -> no SIGKILL.
        worker = _mock_proc(mocker)
        manager = _mock_proc(mocker)
        tray = _mock_proc(mocker)
        check = mocker.MagicMock(return_value=False)
        cascade.cascade_quit(
            worker, manager, tray, second_quit_check=check,
        )
        worker.terminate.assert_called_once()
        manager.terminate.assert_called_once()
        tray.terminate.assert_called_once()
        worker.kill.assert_not_called()
        manager.kill.assert_not_called()
        tray.kill.assert_not_called()

    def test_grace_expiry_still_sigkills(self, mocker, clock):
        # No second quit; wait always times out -> normal SIGKILL
        # escalation path (pre-Fix-C behavior).
        proc = _hung_proc(mocker, clock, pid=7)
        cascade._terminate_with_grace(
            proc, "x", 3.0,
            second_quit_check=lambda: False,
        )
        proc.kill.assert_called_once()

    def test_second_quit_mid_grace_triggers_emergency_kill(self, mocker):
        # Worker hangs during grace; second_quit_check returns True
        # on the first poll -> cascade_quit escalates to SIGKILL-all
        # without waiting out manager/tray grace.
        worker = _mock_proc(mocker, raise_on_wait=True)
        manager = _mock_proc(mocker)
        tray = _mock_proc(mocker)

        calls = {"n": 0}

        def _check():
            calls["n"] += 1
            return True  # second quit present on first poll

        cascade.cascade_quit(
            worker, manager, tray, second_quit_check=_check,
        )
        # Emergency path kills everyone alive.
        worker.kill.assert_called_once()
        manager.kill.assert_called_once()
        tray.kill.assert_called_once()
        # Manager/tray should NOT have been SIGTERMed because cascade
        # aborted before reaching them.
        manager.terminate.assert_not_called()
        tray.terminate.assert_not_called()

    def test_second_quit_after_grace_expiry_kills_survivors(
        self, mocker, clock,
    ):
        """FR-21 / #79, #369: the worker is SIGKILLed when its grace
        expires; a second quit that arrives afterwards (in the manager
        grace) SIGKILLs the survivors at once."""
        worker = _hung_proc(mocker, clock, pid=1)
        manager = _hung_proc(mocker, clock, pid=2)
        tray = _mock_proc(mocker)

        cascade.cascade_quit(
            worker, manager, tray,
            second_quit_check=lambda: worker.killed_at is not None,
        )

        worker.kill.assert_called_once()
        assert worker.killed_at == pytest.approx(cascade.WORKER_GRACE_SECONDS)
        # Survivors die on the first poll of the manager grace, not at
        # its end, and the tray is never asked to stop gracefully.
        manager.kill.assert_called_once()
        assert manager.killed_at - worker.killed_at < cascade.MANAGER_GRACE_SECONDS
        tray.kill.assert_called_once()
        tray.terminate.assert_not_called()
