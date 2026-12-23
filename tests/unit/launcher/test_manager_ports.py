# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""No manager starts while another program uses one of its loopback ports (#610)."""

from __future__ import annotations

import pytest

from launcher import component_state as cs
from launcher import loop_decisions as ld
from launcher import manager_ports, starting, supervision
from launcher import running_children as rc
from launcher.health_probe import QuitRequested
from tests.unit.launcher._loop_fakes import FakeProc, make_ctx

TEXT = "The manager could not start: another program is using port 8088 on this computer."


@pytest.fixture
def ticking():
    """A clock that goes on a second at every reading."""
    seconds = iter(range(1000))
    return lambda: float(next(seconds))


@pytest.fixture
def launch(mocker, _free_manager_ports):
    """``starting`` with its collaborators mocked; port 8088 is busy."""
    mocker.patch.object(starting.caddy_wiring, "configured_public_port", return_value=8080)
    mocker.patch.object(starting.caddy_wiring, "stop_caddy")
    mocker.patch.object(starting.caddy_wiring, "loopback_ports", return_value=(8089, 8090, 8088))
    mocker.patch.object(starting.proxy_trust, "new_secret")
    mocker.patch.object(starting.supervision, "stop_broadcaster")
    mocker.patch.object(starting, "quit_aware_wait")
    starting.quit_aware_wait.return_value = False
    _free_manager_ports.side_effect = lambda port: port != 8088
    return mocker.patch.object(starting.components, "start_manager")


def test_the_managers_own_ports_are_the_two_waitress_ones(mocker):
    """#610: Caddy's loopback port is not the manager's."""
    mocker.patch.object(manager_ports.caddy_wiring, "loopback_ports", return_value=(8089, 8090, 8088))

    assert manager_ports.ports() == (8090, 8088)


def test_starting_with_a_taken_port_starts_no_manager_and_names_the_port(launch, tmp_path, ticking):
    """#610: the reason, and no manager process."""
    ctx = make_ctx(tmp_path, clock=ticking)

    assert starting.start_mode(ctx, "manager") == ld.Decision(ld.FAILED, reason=TEXT)
    launch.assert_not_called()


def test_a_quit_during_the_wait_for_a_port_gets_through(launch, tmp_path, ticking):
    """#610: not turned into a start failure."""
    starting.quit_aware_wait.side_effect = QuitRequested()

    with pytest.raises(QuitRequested):
        starting.start_mode(make_ctx(tmp_path, clock=ticking), "manager")
    launch.assert_not_called()


def test_in_running_the_start_stays_pending_and_costs_no_restart(parts, tmp_path, _free_manager_ports):
    """#610: each pass checks once and goes on; after 2 s the reason names the port; the manager is
    started as soon as the port is free, and the wait was no stop of a manager."""
    _free_manager_ports.side_effect = lambda port: port != 8088
    ctx = make_ctx(tmp_path, mode="manager", port=8080, clock=parts.clock)
    ctx.states.reset("manager", manager_up=False, worker_up=False)
    ctx.states.enter("manager", cs.Target(cs.PENDING, due=parts.clock.now))
    manager = ctx.states.get("manager")

    assert rc.step(ctx) is None
    assert manager.reason is None
    for _ in range(20):  # far longer than the restart limit would allow
        parts.clock.now += 100
        assert rc.step(ctx) is None

    parts.start_manager.assert_not_called()
    assert (manager.state, manager.reason, manager.stop_times) == (cs.PENDING, TEXT, [])
    assert [c.kwargs["reason"] for c in parts.state.write_launcher_state.call_args_list] == [TEXT]
    _free_manager_ports.side_effect = lambda port: True
    rc.step(ctx)
    parts.start_manager.assert_called_once_with(ctx.manager_log)
    assert (manager.state, manager.reason) == (cs.STARTING, None)


def test_a_new_request_to_start_gets_its_own_two_seconds(parts, tmp_path, _free_manager_ports):
    """#610: a tray Restart does not inherit how long the port was busy before."""
    _free_manager_ports.return_value = False
    ctx = make_ctx(tmp_path, mode="manager", port=8080, clock=parts.clock)
    ctx.states.reset("manager", manager_up=False, worker_up=False)
    ctx.states.enter("manager", cs.Target(cs.PENDING, due=parts.clock.now))
    rc.step(ctx)
    parts.clock.now += 10

    rc.restart(ctx, "manager", parts.clock.now)
    rc.step(ctx)

    assert ctx.states.get("manager").reason is None


def test_the_port_reason_is_the_newest_and_is_noted_once():
    """#610: the tray shows the busy port even when the worker failed after the manager did, and the
    passes that follow note nothing new (no log line every pass while the port stays taken)."""
    states = cs.Components()
    states.reset("manager_worker", manager_up=True, worker_up=True)
    states.enter("manager", cs.Target(cs.PENDING, reason="restarting"))
    states.enter("worker", cs.Target(cs.PAUSED, reason="paused"))

    assert states.note_reason("manager", TEXT) is True
    assert (states.current_reason(), states.last_reason) == (TEXT, TEXT)
    assert states.note_reason("manager", TEXT) is False


def test_a_worker_without_a_listener_of_its_own_is_not_up(parts, tmp_path):
    """#610: a page that answers for another program does not count as the worker's."""
    supervision._reset_quit_requested_for_tests()
    parts.probe.return_value = True
    parts.listening.return_value = False
    ctx = make_ctx(tmp_path, mode="manager_worker", manager=FakeProc(pid=1), worker=FakeProc(pid=2), clock=parts.clock)
    ctx.states.reset("manager_worker", manager_up=True, worker_up=True)
    ctx.states.begin_start("worker", parts.clock.now)

    rc.step(ctx)

    assert ctx.states.get("worker").state == cs.STARTING
    parts.listening.assert_called_once_with(2, None)


def test_starting_asks_for_the_workers_own_listener(mocker, tmp_path):
    """#610: the health wait of the first start gets the check of the worker's own process tree."""
    mocker.patch.object(starting, "worker_health_port", return_value=8081)
    mocker.patch.object(starting.components, "start_worker", return_value=FakeProc(pid=2))
    wait = mocker.patch.object(starting.health_probe, "wait_for_health", return_value=True)
    own = mocker.patch.object(starting.waitress_ready, "listener_is_ours", return_value=True)

    assert starting._start_worker(make_ctx(tmp_path)) is None

    assert wait.call_args.kwargs["ready"]() is True
    own.assert_called_once_with(2)
