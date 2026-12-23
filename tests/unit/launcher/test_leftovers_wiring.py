# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where the launcher reads the record, ends what is left and records its children (#610)."""
from __future__ import annotations

import pytest

from launcher import children_record, components, leftovers, machine_loop, run_launcher, unattended
from launcher import loop_decisions as ld
from launcher.health_probe import QuitRequested


@pytest.mark.parametrize("start, role", [
    (lambda log: components.start_manager(log), "manager"),
    (lambda log: components.start_worker(log), "worker"),
    (lambda log: components.start_setup_mode(8080, log), "setup"),
    (lambda log: components.start_unattended_setup(log, {}, log), "unattended_setup"),
    (lambda log: components.start_tray("secret"), "tray"),
], ids=["manager", "worker", "setup", "unattended", "tray"])
def test_every_child_is_recorded_right_after_it_starts(mocker, tmp_path, start, role):
    """#610: each under its own role."""
    popen = mocker.patch.object(components.subprocess, "Popen")
    note = mocker.patch.object(children_record, "note")

    start(tmp_path / "start.log")

    note.assert_called_once_with(role, popen.return_value)


def test_caddy_is_recorded_on_every_spawn(mocker):
    """#610: the supervisor is given the record's callback."""
    from launcher import caddy_launcher
    build = mocker.patch.object(caddy_launcher, "CaddySupervisor")
    mocker.patch.object(caddy_launcher, "_load_manager_renderer")
    note = mocker.patch.object(children_record, "note")
    names = ("caddyfile_path", "public_tls_port", "loopback_plaintext_port", "cert_path", "key_path",
             "manager_data_dir", "waitress_public_port", "waitress_internal_port", "binary_path")

    caddy_launcher.build_manager_caddy_supervisor(**{name: "x" for name in names})
    build.call_args.kwargs["on_spawn"]("proc")

    note.assert_called_once_with("caddy", "proc")


class _Ctx:
    """Just what ``run_loop`` reads on the way to its first state and out again."""

    worker = manager = setup_proc = tray = params_dir = None

    def second_quit_check(self):
        return False


@pytest.fixture
def loop(mocker):
    m = mocker.MagicMock()
    for name in ("setup_state", "cascade", "caddy_wiring", "supervision"):
        mocker.patch.object(machine_loop, name)
    machine_loop.supervision.was_signalled.return_value = False
    mocker.patch.object(machine_loop, "raise_if_quit")
    mocker.patch.object(machine_loop, "initial_decision", return_value=ld.Decision(ld.STARTING, mode="worker"))
    m.close = mocker.patch.object(machine_loop.leftovers, "close_earlier", return_value=[])
    m.step = mocker.patch.object(machine_loop, "_step", side_effect=QuitRequested)
    return m


def test_the_loop_ends_leftovers_before_its_first_state_and_shows_it(loop):
    """#610: the tray's state says what is being closed; then the normal first state."""
    loop.close.side_effect = lambda record, wait, on_waiting: on_waiting() or []

    machine_loop.run_loop(_Ctx())

    machine_loop.setup_state.write_launcher_state.assert_any_call(ld.STARTING, reason=leftovers.WAITING)
    assert loop.close.call_args.kwargs["wait"] is machine_loop.quit_aware_wait
    assert loop.step.call_args.args[1].state == ld.STARTING


def test_a_start_that_cannot_end_something_goes_to_failed(loop):
    """#610: FAILED names the role; nothing is started."""
    loop.close.return_value = ["worker"]

    machine_loop.run_loop(_Ctx())

    first = loop.step.call_args.args[1]
    assert first.state == ld.FAILED and "the worker" in first.reason
    machine_loop.initial_decision.assert_not_called()


def test_quit_works_during_the_wait(loop):
    """#610: the wait raises the quit; the loop stops without a first state."""
    loop.close.side_effect = QuitRequested

    assert machine_loop.run_loop(_Ctx()) == 0

    loop.step.assert_not_called()
    machine_loop.cascade.cascade_quit.assert_called_once()


@pytest.mark.parametrize("left, restart, state", [
    (["worker"], True, ld.FAILED), ([], True, ld.STARTING), ([], False, None),
], ids=["still-running", "restart-clear", "reset-clear"])
def test_failed_tries_the_leftovers_again_before_a_restart_or_reset(mocker, loop, left, restart, state):
    """#610: nothing starts or is reset beside what an earlier launcher left."""
    mocker.patch.object(children_record, "current", return_value=mocker.Mock(blocked=True))
    loop.close.return_value = left

    nxt = machine_loop._retry_leftovers(restart=restart)

    assert (nxt.state if nxt else None) == state


@pytest.fixture
def boot(mocker, settings_dir):
    mocker.patch.object(run_launcher, "acquire_single_instance_lock", return_value=object())
    mocker.patch.object(run_launcher, "release_lock")
    mocker.patch("launcher.logging_setup.configure")
    mocker.patch.object(run_launcher, "_boot", return_value=0)
    mocker.patch.object(run_launcher.diagnostics, "install_diagnostics")
    m = mocker.MagicMock()
    m.reset = mocker.patch.object(run_launcher.reset_setup, "reset_stopped")
    m.take_over = mocker.patch.object(leftovers, "take_over")
    m.require = mocker.patch.object(leftovers, "require_closed")
    mocker.patch.object(children_record, "bind")
    return m


@pytest.mark.parametrize("argv, code, said", [
    ([], 0, "already running"), (["--reset-setup"], 1, "Sethlans is running"),
], ids=["start", "reset"])
def test_a_running_recorded_launcher_is_refused_like_a_held_lock(boot, capsys, argv, code, said):
    """#610: the existing texts; nothing is bound, reset or started."""
    boot.take_over.return_value = None

    assert run_launcher._main(argv) == code

    assert said in capsys.readouterr().err
    boot.reset.assert_not_called()
    children_record.bind.assert_not_called()


def test_reset_setup_changes_nothing_while_something_cannot_be_ended(boot, capsys):
    """#610: it says what still runs."""
    boot.require.side_effect = leftovers.StillRunning("the worker still runs. Nothing was changed.")

    assert run_launcher._main(["--reset-setup"]) == 1

    assert "the worker" in capsys.readouterr().err
    boot.reset.assert_not_called()
    run_launcher._boot.assert_not_called()


def test_unattended_setup_ends_leftovers_before_its_child(mocker, boot, tmp_path, capsys):
    """#610: and does not run while something of an earlier launcher cannot be ended."""
    boot.require.side_effect = leftovers.StillRunning("the manager still runs. Nothing was changed.")
    mocker.patch.object(unattended, "system_refusal", return_value=None)
    child = mocker.patch.object(unattended, "run_child")

    assert run_launcher._main(["--setup-file", str(tmp_path / "a.ini")]) == unattended.EXIT_FAILED

    child.assert_not_called()
    err = capsys.readouterr().err
    assert "the manager still runs" in err and "could not be prepared" not in err


def test_the_launcher_leaves_the_record_before_the_lock_is_free(mocker):
    """#610: whoever takes the lock next must not find this launcher on record as running."""
    order = mocker.Mock()
    mocker.patch.object(children_record, "close", order.close)
    mocker.patch.object(run_launcher, "release_lock", order.release)

    run_launcher._release("lock")

    assert order.mock_calls == [mocker.call.close(), mocker.call.release("lock")]


def test_a_start_stops_the_old_broadcaster_before_the_clean_up(mocker, loop):
    """#610: the params a crashed launcher left would tell the LAN of its old manager meanwhile."""
    order = mocker.Mock()
    order.attach_mock(machine_loop.supervision.stop_broadcaster, "stop")
    order.attach_mock(loop.close, "close")
    ctx = _Ctx()
    ctx.params_dir = "params"

    machine_loop.run_loop(ctx)

    assert [c[0] for c in order.mock_calls[:2]] == ["stop", "close"]
    assert order.mock_calls[0] == mocker.call.stop("params")
