# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The post-tick driver of one child action (UP-SND-2, UP-UI-5, UP-UI-6)."""
import importlib

import pytest


def status(stage="scan", text="", done=0, total=0, state="running"):
    return {'seq': 1, 'state': state, 'stage': stage, 'text': text, 'done_bytes': done, 'total_bytes': total}


class Child:
    """``child_proc`` as the driver sees it: ``poll`` hands out the scripted statuses, the last one ends it."""

    def __init__(self, statuses):
        self.statuses, self.running, self.calls = list(statuses), True, []

    def deadline(self, now):
        self.calls.append(("deadline", now))

    def poll(self, now):
        self.calls.append(("poll", now))
        if not self.statuses:
            return None
        current = self.statuses.pop(0)
        self.running = bool(self.statuses)
        return current


@pytest.fixture
def driver(ue, plugin, monkeypatch):
    """``make(statuses, on_status, on_done)`` gives a started driver and its scripted child."""
    tick = importlib.import_module("sethlans_unreal.glue.tick")

    def make(statuses, on_status=lambda s: None, on_done=lambda s: None):
        child = Child(statuses)
        for name in ("deadline", "poll"):
            monkeypatch.setattr(tick, name, getattr(child, name))
        monkeypatch.setattr(tick, "is_running", lambda: child.running)
        result = tick.Driver(on_status, on_done)
        result.begin()
        return result, child
    return make


def _lines(ue):
    return [text for kind, text in ue.state.logs if kind == "log"]


def test_a_stage_change_and_each_five_percent_are_logged_once(ue, driver):
    """UP-UI-5: one line when the stage changes, and while zipping each time done*20//total goes up; a tick with
    nothing new logs nothing."""
    zipping = [status("zipping", f"zipping {done} %", done, 100) for done in (0, 3, 5, 7, 12, 12)]
    steps = [status("scan", "reading the project folder…"), *zipping, status("hashing", "hashing…", 50, 100),
             status("", "", state="done")]
    run, child = driver(steps)
    for now in range(len(steps) + 1):
        run.step(now)
    assert _lines(ue) == ["Sethlans: reading the project folder…", "Sethlans: zipping 0 %", "Sethlans: zipping 5 %",
                          "Sethlans: zipping 12 %", "Sethlans: hashing…"]
    assert child.calls[:2] == [("deadline", 0), ("poll", 0)]


def test_the_last_status_unregisters_before_on_done_and_once(ue, driver):
    """UP-SND-2, UP-UI-6: the callback is registered by ``begin``, unregistered once before ``on_done`` runs
    (so a modal may open there), and ``on_done`` gets the final status once."""
    seen = []
    run, _child = driver([status(), status(state="done", stage="")],
                         on_status=lambda s: seen.append(("status", len(ue.state.unregistered))),
                         on_done=lambda s: seen.append(("done", len(ue.state.unregistered), s['state'])))
    assert len(ue.state.registered) == 1
    for now in range(4):
        run.step(now)
    assert seen == [("status", 0), ("done", 1, "done")] and ue.state.unregistered == ["handle"]


def test_a_raising_on_status_is_logged_once_and_the_final_status_still_arrives(ue, driver):
    """UP-SND-2: a callback bug is one error line (not one per frame) and does not stop the driver."""
    done = []

    def boom(_status):
        raise RuntimeError("boom")
    run, _child = driver([status(text="a"), status(text="b"), status(state="done", stage="")], on_status=boom,
                         on_done=done.append)
    for now in range(4):
        run.step(now)
    errors = [text for kind, text in ue.state.logs if kind == "error"]
    assert errors == ["Sethlans: status callback: RuntimeError: boom"] and len(done) == 1


def test_a_failing_poll_is_logged_once_per_text_and_the_driver_keeps_ticking(ue, driver, monkeypatch):
    """UP-SND-2: ``poll`` and ``deadline`` are built not to raise; a bug is logged once, not every frame."""
    tick = importlib.import_module("sethlans_unreal.glue.tick")
    run, _child = driver([])

    def broken(now):
        raise OSError("disk")
    monkeypatch.setattr(tick, "poll", broken)
    monkeypatch.setattr(tick, "deadline", broken)
    for now in range(3):
        run.step(now)
    errors = [text for kind, text in ue.state.logs if kind == "error"]
    assert errors == ["Sethlans: deadline: OSError: disk", "Sethlans: poll: OSError: disk"]


def test_the_last_status_reaches_on_done_once_even_if_logging_or_unregistering_raises(ue, driver, monkeypatch):
    """UP-SND-2: a failing log line or unregister must not keep the final status from ``on_done``."""
    tick = importlib.import_module("sethlans_unreal.glue.tick")

    def boom(*args):
        raise RuntimeError("boom")
    monkeypatch.setattr(tick.Driver, "_log", boom)
    monkeypatch.setattr(ue, "unregister_slate_post_tick_callback", boom)
    done = []
    run, _child = driver([status(state="done", stage="")], on_done=done.append)
    for now in range(3):
        run.step(now)
    assert len(done) == 1


def test_a_driver_with_no_child_finishes_once_as_failed_and_begin_is_not_repeated(ue, driver):
    """UP-SND-2: no status and no child ends the driver with a made-up failed status; a second ``begin`` raises."""
    done = []
    run, child = driver([], on_done=done.append)
    child.running = False
    with pytest.raises(RuntimeError):
        run.begin()
    for now in range(3):
        run.step(now)
    with pytest.raises(RuntimeError):  # a finished driver serves no second action
        run.begin()
    assert [(s['state'], s['error']) for s in done] == [("failed", "The background process is not running.")]
    assert ue.state.unregistered == ["handle"]


def test_a_step_inside_on_status_returns_at_once(ue, driver):
    """UP-SND-2: a modal pumps Slate, so ``step`` called from ``on_status`` does no ``poll``."""
    counts = []
    holder = []

    def nested(_status):
        counts.append(len(child.calls))
        holder[0].step(99)
        counts.append(len(child.calls))
    run, child = driver([status(), status()], on_status=nested)
    holder.append(run)
    run.step(0)
    assert counts[0] == counts[1]
