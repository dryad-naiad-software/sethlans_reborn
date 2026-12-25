# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""``shared/tray/worker_poller.py``: when the worker is asked and what is kept of it (#708).

The thread's loop runs here on the test's own thread, over a wake event that carries out a step
per wait, so nothing sleeps.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="PySide6 required for the tray")
pytest.importorskip("pytestqt", reason="pytest-qt required for qapp")

from PySide6.QtTest import QSignalSpy  # noqa: E402

from shared.tray import worker_poller as wp  # noqa: E402
from shared.tray import worker_state as ws  # noqa: E402

FAILS = OSError("refused")


def answer(jobs=0, boot_id="old", **worker):
    return {"worker": {"manager_state": "accepted", "paused": False, "boot_id": boot_id, **worker},
            "active_jobs": [{}] * jobs}


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


class SteppedWake:
    """Stands for the wake event: each wait notes its timeout and runs the next step, then stops the loop."""

    def __init__(self, poller, steps):
        self.poller, self.steps, self.waits = poller, list(steps), []

    def wait(self, timeout):
        self.waits.append(timeout)
        if self.steps:
            self.steps.pop(0)()
        else:
            self.poller.stop()

    def set(self):
        pass

    clear = set


@pytest.fixture
def poller(qapp, mocker):
    made = wp.WorkerPoller(clock=Clock())
    made.fetch = mocker.patch.object(made, "_fetch")
    made.follow(True)
    return made


def ask(poller, *outcomes):
    """One ask per outcome (an answer, or an exception for a failed one); the state after each."""
    states = []
    for outcome in outcomes:
        poller.fetch.side_effect = [outcome]
        poller._ask(poller._generation)
        states.append(poller.state)
    return states


def test_three_failed_asks_in_a_row_are_not_answering_and_a_good_one_shows_at_once(poller):
    """#708: starting until the first answer; the last state stands for two failed asks; a good answer
    between them starts the count again."""
    assert ask(poller, FAILS, FAILS, answer(), FAILS, FAILS, answer(1), FAILS, FAILS, FAILS, FAILS, answer()) == [
        ws.STARTING, ws.STARTING, ws.IDLE, ws.IDLE, ws.IDLE, ws.RENDERING, ws.RENDERING, ws.RENDERING,
        ws.NOT_ANSWERING, ws.NOT_ANSWERING, ws.IDLE]


@pytest.mark.parametrize("outcome", [[], ws.WrongAnswer("HTTP 302")])
def test_a_wrong_answer_is_not_answering_at_once(poller, outcome):
    """#708: another program on the port, not a worker that is only slow."""
    assert ask(poller, answer(1), outcome) == [ws.RENDERING, ws.NOT_ANSWERING]


def test_a_bad_port_setting_is_a_failed_ask(poller, mocker, monkeypatch):
    """#708: the port reader raises ``ValueError``; the thread goes on."""
    mocker.stop(poller.fetch)
    monkeypatch.setenv("SETHLANS_WORKER_UI_PORT", "x")
    opened = mocker.patch.object(wp, "open_loopback")
    for _ in range(3):
        poller._ask(poller._generation)
    assert poller.state == ws.NOT_ANSWERING and not opened.called


def test_only_a_change_is_signalled(poller):
    """#708: the icon and the sections refresh when the state changed, not every 5 s."""
    spy = QSignalSpy(poller.state_changed)
    ask(poller, answer(), answer(), FAILS, answer(1), answer(1))
    assert spy.count() == 2


def test_nothing_is_asked_while_the_phase_has_no_worker(qapp, mocker):
    """#708: no worker in the phase: no request and no timed wait; with one: at once, then every 5 s."""
    poller = wp.WorkerPoller()
    fetch = mocker.patch.object(poller, "_fetch", return_value=answer())
    counts = []

    def step(change=lambda: None):
        def run():
            counts.append(fetch.call_count)
            change()
        return run

    poller._wake = wake = SteppedWake(poller, [
        step(), step(lambda: poller.follow(True)), step(), step(lambda: poller.follow(False)), step()])
    poller._run()
    assert wake.waits == [None, None, wp.POLL_SECONDS, wp.POLL_SECONDS, None, None]
    assert counts == [0, 0, 1, 2, 2] and fetch.call_count == 2


def test_a_new_phase_starts_over_and_drops_an_answer_under_way(poller):
    """#708: after a full restart no "Rendering" of the old worker stands, not even from a request that was
    sent before; the same phase again changes nothing."""
    ask(poller, answer(1))
    poller.follow(True)
    assert poller.state == ws.RENDERING
    sent_before = poller._generation
    poller.follow(False)
    poller.follow(True)
    assert poller.state == ws.STARTING
    poller.fetch.side_effect = [answer(1)]
    poller._ask(sent_before)
    assert poller.state == ws.STARTING


def test_restart_worker_shows_starting_until_the_new_worker_answers(poller):
    """#708: the old worker answers while it stops, then nobody does; neither shows. The first answer with
    another boot id does, and later failures count as ever."""
    ask(poller, answer(1))
    spy = QSignalSpy(poller.state_changed)
    poller.restart_asked()
    assert poller.state == ws.STARTING and spy.count() == 1
    assert ask(poller, answer(1), answer(1), FAILS, FAILS, FAILS, FAILS) == [ws.STARTING] * 6
    assert ask(poller, answer(boot_id="new"), FAILS, FAILS, FAILS) == [ws.IDLE, ws.IDLE, ws.IDLE, ws.NOT_ANSWERING]


@pytest.mark.parametrize(("outcome", "state"), [(answer(1), ws.RENDERING), (FAILS, ws.NOT_ANSWERING)])
def test_the_wait_for_a_new_worker_ends(poller, outcome, state):
    """#708: a restart request the launcher dropped, or a worker that never comes back, does not leave
    "Starting..." for good."""
    ask(poller, answer(1))
    poller.restart_asked()
    ask(poller, FAILS, FAILS)
    poller._clock.now = wp.RESTART_HOLD_SECONDS
    assert ask(poller, outcome) == [state]


def test_a_stopped_poller_signals_nothing(poller):
    """#708: an answer that comes after the shutdown began never reaches Qt."""
    spy = QSignalSpy(poller.state_changed)
    poller.stop()
    assert ask(poller, answer(1)) == [ws.STARTING] and spy.count() == 0
