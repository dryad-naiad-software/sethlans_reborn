# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.starting` (``STARTING`` and the entry into ``RUNNING``)."""

from __future__ import annotations

import pytest

from launcher import component_state as cs
from launcher import loop_decisions as ld
from launcher import starting
from shared.settings_file_io import SettingsPermissionError
from tests.unit.launcher._loop_fakes import FakeProc, make_ctx

PORT = 9443


@pytest.fixture
def parts(mocker):
    """Collaborators mocked; manager and worker both start and answer."""
    m = mocker.MagicMock()
    m.order = []
    m.manager, m.worker = FakeProc(pid=1), FakeProc(pid=2)
    m.state = mocker.patch.object(starting, "setup_state")
    m.login = mocker.patch.object(starting.login_control, "apply_setting")
    m.stop_broadcaster = mocker.patch.object(starting.supervision, "stop_broadcaster")
    mocker.patch.object(starting.caddy_wiring, "configured_public_port", return_value=PORT)
    m.caddy = mocker.patch.object(starting.caddy_wiring, "start_or_retarget",
                                  side_effect=lambda port: m.order.append("caddy"))
    m.stop_caddy = mocker.patch.object(starting.caddy_wiring, "stop_caddy",
                                       side_effect=lambda: m.order.append("stop_caddy"))
    mocker.patch.object(starting.caddy_wiring, "loopback_ports", return_value=(8089, 8090, 8088))
    mocker.patch.dict(starting.proxy_trust.os.environ, {starting.proxy_trust.SECRET_ENV: "a-secret"})
    m.listening = mocker.patch.object(starting.waitress_ready, "wait_until_listening",
                                      side_effect=lambda *a, **k: m.order.append("listening") or True)
    m.start_manager = mocker.patch.object(starting.components, "start_manager",
                                          side_effect=lambda log: m.order.append("manager") or m.manager)
    m.start_worker = mocker.patch.object(starting.components, "start_worker",
                                         side_effect=lambda log: m.order.append("worker") or m.worker)
    m.health = mocker.patch.object(starting.health_probe, "wait_for_health",
                                   side_effect=lambda url, proc, timeout, **_: m.order.append(f"health:{proc.pid}") or True)
    mocker.patch.object(starting, "worker_health_port", return_value=8081)
    m.browser = mocker.patch.object(starting.browser_launch, "open_browser")
    mocker.patch.object(starting.browser_launch, "is_headless", return_value=False)
    return m


def test_manager_worker_starts_the_worker_after_the_manager_answers(parts, tmp_path):
    """FR-LN-1, FR-FS-3: Caddy on [server] port, the manager (its stderr in
    manager-start.log), its health, and only then the worker. Entering STARTING deletes the
    token file (security review L1) and stops the old broadcaster."""
    ctx = make_ctx(tmp_path)

    nxt = starting.start_mode(ctx, "manager_worker")

    assert nxt == ld.Decision(ld.RUNNING, mode="manager_worker")
    assert parts.order == ["stop_caddy", "manager", "listening", "caddy", "health:1", "worker", "health:2"]
    assert parts.listening.call_args.args[:2] == (8090, parts.manager)  # #420: the manager's own listener
    parts.start_manager.assert_called_once_with(ctx.manager_log)
    parts.start_worker.assert_called_once_with(ctx.worker_log)  # #489
    assert parts.health.call_args_list[0].args[0] == f"https://127.0.0.1:{PORT}/api/health/"
    assert 0 < parts.health.call_args_list[0].kwargs["timeout"] <= starting.HEALTH_TIMEOUT  # one shared budget (#420)
    assert (ctx.manager, ctx.worker, ctx.port) == (parts.manager, parts.worker, PORT)
    parts.state.write_launcher_state.assert_called_once_with(ld.STARTING)
    parts.state.delete_token.assert_called_once_with()
    parts.stop_broadcaster.assert_called_once_with(ctx.params_dir)  # before the manager writes its own


def test_worker_mode_stops_caddy_and_starts_only_the_worker(parts, tmp_path):
    """In worker mode the manager's Caddy stops and only the worker runs."""
    ctx = make_ctx(tmp_path)

    assert starting.start_mode(ctx, "worker").state == ld.RUNNING

    parts.stop_caddy.assert_called_once()
    parts.start_manager.assert_not_called()
    assert parts.order == ["stop_caddy", "worker", "health:2"] and ctx.port is None


@pytest.mark.parametrize("setup_kind, expected", [
    pytest.param(ld.SETUP_BY_BROWSER, ld.Decision(ld.SETUP, token=ld.TOKEN_SAME, reason="db", last_failure="db"),
                 id="right-after-setup"),
    pytest.param(None, ld.Decision(ld.FAILED, reason="db"), id="normal-start"),
])
def test_a_manager_that_ends_is_decided_with_its_reason(parts, mocker, tmp_path, setup_kind, expected):
    """FR-LN-6: the manager's end goes to decide_after_manager_exit with its
    exit code and the reason from manager-start.log."""
    parts.health.side_effect = lambda url, proc, timeout, **_: proc.end(11) or False
    reason = mocker.patch.object(starting.components, "failure_reason", return_value="db")
    ctx = make_ctx(tmp_path, setup_kind=setup_kind)

    assert starting.start_mode(ctx, "manager") == expected
    reason.assert_called_once_with(ctx.manager_log, 11)
    assert ctx.manager is None
    assert parts.stop_broadcaster.call_count == 2  # before the start, and after the failure
    parts.start_worker.assert_not_called()


def test_a_manager_that_never_answers_is_stopped(parts, tmp_path):
    """FR-LN-1: health waits 180 s while the manager lives; then it is stopped and fails."""
    parts.health.side_effect = lambda url, proc, timeout, **_: False

    nxt = starting.start_mode(make_ctx(tmp_path), "manager")

    assert nxt == ld.Decision(ld.FAILED, reason="The manager did not answer within 180 s")
    assert parts.manager.terminated


def test_a_server_host_this_computer_lacks_fails_before_the_manager(parts, mocker, tmp_path):
    """#706: an address that went away (DHCP) is a start failure whose tray reason names the setting;
    neither the manager nor Caddy starts, and nothing falls back to every address."""
    mocker.patch.object(starting.public_host, "wait_for_address",
                        side_effect=starting.public_host.AddressMissingError("[server] host is 192.0.2.5"))

    nxt = starting.start_mode(make_ctx(tmp_path), "manager")

    assert nxt == ld.Decision(ld.FAILED, reason="The manager could not start: [server] host is 192.0.2.5")
    # The old Caddy was stopped before the wait: it must not forward to a port nobody holds (#420).
    assert parts.order == ["stop_caddy"]


def test_a_held_start_log_is_a_clear_failure(parts, tmp_path):
    """6a review gate: on Windows an earlier manager holding manager-start.log makes its
    replacement fail; that is a clear failure, never a hang or a raise."""
    parts.start_manager.side_effect = PermissionError("in use")

    nxt = starting.start_mode(make_ctx(tmp_path), "manager")

    assert nxt.state == ld.FAILED
    assert nxt.reason == ("The manager could not start: manager-start.log could not be replaced "
                          "(an earlier manager may still hold it)")


@pytest.mark.parametrize("mode, expected", [
    pytest.param("worker", ld.Decision(ld.FAILED, reason="The worker stopped with exit code 4"), id="worker-mode"),
    pytest.param("manager_worker", ld.Decision(ld.RUNNING, mode="manager_worker",
                                               reason="The worker stopped with exit code 4"), id="manager-runs-on"),
])
def test_a_worker_that_ends(parts, tmp_path, mode, expected):
    """FR-LN-1: in worker mode the worker's end fails the start; in manager_worker the
    manager runs on and the worker's end is reported."""
    def health(url, proc, timeout, **_):
        if proc is parts.worker:
            proc.end(4)
            return False
        return True
    parts.health.side_effect = health

    assert starting.start_mode(make_ctx(tmp_path), mode) == expected


@pytest.mark.parametrize("setup_kind, print_url, opens", [
    pytest.param(ld.SETUP_BY_BROWSER, False, False, id="after-browser-setup"),
    pytest.param(ld.SETUP_UNATTENDED, False, True, id="after-unattended-setup"),
    pytest.param(ld.SETUP_UNATTENDED, True, False, id="print-url-prints-instead"),
])
def test_enter_running(parts, tmp_path, capsys, setup_kind, print_url, opens):
    """FR-LN-2, FR-LN-6: RUNNING clears last_failure, tells the tray, opens
    the dashboard only after an unattended setup (--print-url prints its address instead),
    and forgets the token."""
    ctx = make_ctx(tmp_path, setup_kind=setup_kind, token="t", port=PORT, mode="manager", print_url=print_url)

    starting.enter_running(ctx, None)

    assert (f"https://localhost:{PORT}/" in capsys.readouterr().out) is print_url
    parts.state.clear_last_failure.assert_called_once()
    parts.state.write_launcher_state.assert_called_once_with(ld.RUNNING, port=PORT, reason=None)
    assert ctx.markers_since is not None
    assert parts.browser.called is opens
    assert (ctx.setup_kind, ctx.token) == (None, None)


def test_enter_running_resets_every_component_state(parts, tmp_path):
    """FR-CR-2: entering RUNNING (also after Restart all or Reset) leaves nothing pending: what runs
    is ALIVE, a worker that did not start is classified by its exit code (4: NOT_RESTARTABLE), old stops are forgotten."""
    ctx = make_ctx(tmp_path, mode="manager_worker", port=PORT, manager=FakeProc(pid=1))
    ctx.states.reset("manager_worker", manager_up=True, worker_up=True)
    ctx.states.enter("manager", cs.Target(cs.PENDING, due=99.0, reason="restarting"))
    ctx.states.record_stops("manager", (1.0, 2.0))

    ctx.worker_start_exit = 4  # it exited with its enrollment-failed code

    starting.enter_running(ctx, "The worker could not start")

    assert {n: ctx.states.get(n).state for n in ("manager", "front_door", "worker")} == {
        "manager": cs.ALIVE, "front_door": cs.ALIVE, "worker": cs.NOT_RESTARTABLE}
    assert ctx.states.get("manager").stop_times == []


def test_a_worker_that_ends_gives_its_own_reason(parts, tmp_path):
    """#489, #359, FR-LN-6: the reason of a worker that ends while starting is the one in the
    reason file of ``ctx.worker_log``."""
    ctx = make_ctx(tmp_path)
    ctx.worker_log.parent.mkdir(parents=True)
    starting.components.reason_path(ctx.worker_log).write_text(
        '{"reason": "The worker\'s TLS certificate could not be set up."}', encoding="utf-8")

    def health(url, proc, timeout, **_):
        if proc is parts.worker:
            proc.end(1)
            return False
        return True
    parts.health.side_effect = health

    assert starting.start_mode(ctx, "worker") == ld.Decision(
        ld.FAILED, reason="The worker's TLS certificate could not be set up.")
    assert ctx.worker_start_exit == 1  # kept for enter_running's classification (FR-CR-4)


def test_a_held_worker_start_log_is_a_clear_failure(parts, tmp_path):
    """#489: an earlier worker holding worker-start.log (Windows) is a clear failure, never a raise."""
    parts.start_worker.side_effect = PermissionError("in use")

    nxt = starting.start_mode(make_ctx(tmp_path), "worker")

    assert nxt.state == ld.FAILED
    assert nxt.reason == ("The worker could not start: worker-start.log could not be replaced "
                          "(an earlier worker may still hold it)")


@pytest.mark.parametrize("program", ["manager", "worker"])
def test_a_start_log_that_cannot_be_made_private_is_a_generic_failure(parts, tmp_path, program):
    """#489: ``SettingsPermissionError`` (a ``PermissionError``) must not get the "could not be
    replaced" text; the reason is generic and holds no path."""
    getattr(parts, "start_" + program).side_effect = SettingsPermissionError("Settings folder /x is not owned")

    nxt = starting.start_mode(make_ctx(tmp_path), program)

    assert nxt.state == ld.FAILED
    assert nxt.reason == f"The {program} could not start: its start log could not be made private."


def test_the_login_entry_is_applied_before_starting_is_written(parts, tmp_path):
    """FR-AL-3: on every start of a finished setup the login entry is made to match the setting first."""
    parts.state.write_launcher_state.side_effect = lambda *a, **k: parts.order.append("state")
    parts.login.side_effect = lambda ctx: parts.order.append("login")
    ctx = make_ctx(tmp_path)

    starting.start_mode(ctx, "manager")

    parts.login.assert_called_once_with(ctx)
    assert parts.order[:2] == ["login", "state"]


def test_caddy_never_starts_when_the_manager_does_not_listen(parts, tmp_path):
    """#420: a manager that ended before its own listener answered (its port was taken) is
    reported, and Caddy is never started, so nothing is forwarded to whatever holds the port."""
    parts.listening.side_effect = lambda *a, **k: parts.manager.end(1) or False
    ctx = make_ctx(tmp_path)

    nxt = starting.start_mode(ctx, "manager")

    assert nxt.state == ld.FAILED
    parts.caddy.assert_not_called()
    parts.health.assert_not_called()
    assert ctx.manager is None


def test_caddy_that_cannot_start_stops_the_manager(parts, tmp_path):
    """#420: Caddy starts after the manager now, so a Caddy failure must not leave the manager running."""
    parts.caddy.side_effect = RuntimeError("no binary")

    nxt = starting.start_mode(make_ctx(tmp_path), "manager")

    assert nxt == ld.Decision(ld.FAILED, reason="The manager could not start: no binary")
    assert parts.manager.terminated


def test_the_listener_and_health_waits_share_one_budget(parts, mocker, tmp_path):
    """#420: the time the manager took to listen is taken off the health wait (no 2 x 180 s)."""
    clock = iter([100.0, 100.0 + 170.0, 100.0 + 170.0])
    mocker.patch.object(starting.time, "monotonic", side_effect=lambda: next(clock))

    starting.start_mode(make_ctx(tmp_path), "manager")

    assert parts.listening.call_args.args[2] == pytest.approx(10.0)
    assert parts.health.call_args.kwargs["timeout"] == starting.MIN_HEALTH_SECONDS


def test_a_tray_quit_during_the_listener_wait_is_not_swallowed(parts, tmp_path):
    """#420: QuitRequested from the wait leaves start_mode, as it does from the health wait."""
    parts.listening.side_effect = starting.health_probe.QuitRequested()

    with pytest.raises(starting.health_probe.QuitRequested):
        starting.start_mode(make_ctx(tmp_path), "manager")

    parts.caddy.assert_not_called()


def test_the_manager_gets_a_fresh_secret_not_the_one_of_setup_mode(parts, tmp_path):
    """#561: setup mode's Caddy held the setup secret; the manager (and the Caddy that follows it) gets a new one."""
    from shared import proxy_trust

    seen = {}
    parts.start_manager.side_effect = lambda log: seen.update(secret=proxy_trust.configured_secret()) or parts.manager

    starting.start_mode(make_ctx(tmp_path), "manager")

    assert seen["secret"] not in ("", "a-secret")
