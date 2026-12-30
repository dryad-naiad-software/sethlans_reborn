# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""``shared/tray/app.py``: tray bootstrap and shutdown (FR-LN-4, issue #106)."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="PySide6 required for the tray")
pytest.importorskip("pytestqt", reason="pytest-qt required for qapp")

import signal  # noqa: E402
import sys  # noqa: E402

from shared import run_tray  # noqa: E402
from shared.tray import app  # noqa: E402


@pytest.fixture(autouse=True)
def mac_steps(mocker):
    """The two macOS steps as stand-ins: on a Mac the real ones would change this process."""
    return mocker.patch.object(app, "mac_accessory")


@pytest.fixture
def main_deps(mocker, settings_dir):
    mocker.patch.object(app, "_configure_logging")
    mocker.patch.object(app.launcher_watch, "init")
    deps = {
        "qapp": mocker.patch.object(app, "QApplication"),
        "tray": mocker.patch.object(app, "QSystemTrayIcon"),
        "poller": mocker.patch.object(app, "QtStatePoller"),
        "worker_poller": mocker.patch.object(app, "WorkerPoller"),
        "timer": mocker.patch.object(app, "QTimer"),
        "install": mocker.patch.object(app.app_phase, "install"),
        "first_notice": mocker.patch.object(app.app_phase, "first_notice"),
        "shutdown": mocker.patch.object(app, "_shutdown"),
    }
    return deps


def test_main_starts_the_poller_and_state_timer_in_every_mode(main_deps, settings_dir):
    """The state timer follows the launcher, and the poller (which watches the
    launcher process) runs in every mode, so a worker-only tray also exits with it.
    The first phase's notice is queued last, so it comes once the tray is shown."""
    app.main()
    started = [c.args[1] for c in main_deps["timer"].singleShot.call_args_list]
    assert started[:3] == [main_deps[name].return_value.start for name in ("poller", "worker_poller", "timer")]
    assert len(started) == 4 and not main_deps["first_notice"].called
    started[3]()
    main_deps["first_notice"].assert_called_once()
    main_deps["timer"].return_value.setInterval.assert_called_once_with(app.STATE_POLL_MS)
    main_deps["install"].assert_called_once()
    main_deps["shutdown"].assert_called_once()


def test_the_browser_environment_is_made_once_qt_has_read_its_paths(main_deps, mocker):
    """#831: the bundle's Qt and library paths leave the tray's environment after the application is
    made (Qt needs them then) and before a menu can open a browser or a poller thread runs."""
    order = mocker.Mock()
    order.attach_mock(main_deps["qapp"], "application")
    order.attach_mock(mocker.patch.object(app.outside_env, "clean_this_process"), "clean")
    order.attach_mock(main_deps["poller"], "poller")
    app.main()
    assert [c[0] for c in order.mock_calls if c[0] in ("application", "clean", "poller")] == [
        "application", "clean", "poller"]


def test_the_mac_steps_go_around_the_application_before_anything_is_shown(main_deps, mac_steps, mocker):
    """#368: Qt reads its variable while it creates the application, and the policy must be in
    force before the first icon and menu, or the tray shows a Dock icon."""
    order = mocker.Mock()
    for name, step in (("before", mac_steps.before_qapplication), ("application", main_deps["qapp"]),
                       ("after", mac_steps.after_qapplication), ("icon", main_deps["tray"]),
                       ("menu", main_deps["install"])):
        order.attach_mock(step, name)
    app.main()
    steps = [c[0] for c in order.mock_calls if c[0] in ("before", "application", "after", "icon", "menu")]
    assert steps == ["before", "application", "after", "icon", "menu"]
    mac_steps.after_qapplication.assert_called_once_with(main_deps["qapp"].return_value.platformName.return_value)


def test_main_brands_the_application(main_deps):
    """Issue #106: taskbar / Alt+Tab read "Sethlans"."""
    app.main()
    main_deps["qapp"].return_value.setApplicationDisplayName.assert_called_once_with("Sethlans")


def test_shutdown_runs_even_if_exec_raises(main_deps):
    """The poller is always stopped, whatever ends the event loop."""
    main_deps["qapp"].return_value.exec.side_effect = RuntimeError("boom")
    with pytest.raises(RuntimeError, match="boom"):
        app.main()
    main_deps["shutdown"].assert_called_once()


def test_a_stop_signal_during_exec_still_runs_the_shutdown(qapp, mocker, monkeypatch, settings_dir):
    """7c concurrency review: SIGTERM (the launcher's terminate() on POSIX) or Ctrl+C,
    raised while the real event loop runs, ends exec() through the stop timer, so the
    shutdown runs and a copied setup token leaves the clipboard. (sys.exit in the
    handler ended the process from inside a Qt slot and skipped the shutdown, and pytest
    with it, silently; ``sys.exit`` is replaced here so such a handler fails the test.)"""
    for name in ("_configure_logging", "QSystemTrayIcon", "QtStatePoller", "WorkerPoller", "QObject"):
        mocker.patch.object(app, name)
    mocker.patch.object(app.launcher_watch, "init")
    mocker.patch.object(app, "QApplication", return_value=qapp)
    for name in ("install", "tick", "first_notice"):
        mocker.patch.object(app.app_phase, name)
    cleared = mocker.patch.object(app.clipboard, "clear_copied_token")
    monkeypatch.setattr(app, "_stop_requested", False)
    exits = []
    monkeypatch.setattr(sys, "exit", lambda *args: exits.append(args))
    raised = getattr(signal, "SIGTERM", signal.SIGINT)
    previous = {s: signal.getsignal(s) for s in {signal.SIGINT, raised}}
    guard = []  # only if the stop signal did not end exec(): a hang net, long on purpose (#449)
    guard_timer = app.QTimer()  # owned and stopped here, so it never quits a later test's qapp
    guard_timer.setSingleShot(True)
    guard_timer.timeout.connect(lambda: guard.append("timeout") or qapp.quit())
    try:
        run_tray.install_signal_handlers(app.handle_stop_signal)
        app.QTimer.singleShot(0, lambda: signal.raise_signal(raised))
        guard_timer.start(60_000)  # exec() ends on the 200 ms stop timer; only a real hang waits this long (#449)
        app.main()
    finally:
        guard_timer.stop()
        for signum, handler in previous.items():
            signal.signal(signum, handler)
    assert (guard, exits) == ([], []) and app._stop_requested
    cleared.assert_called_once()


def test_poller_signals_are_queued_to_the_gui_thread(mocker):
    """6c review F3: the poller thread's signals reach the GUI thread through
    ``Qt.QueuedConnection``, and ``launcher_gone`` quits the tray (FR-19c)."""
    ctx, tray, qt_app = mocker.Mock(), mocker.Mock(), mocker.Mock()
    app._connect_poller(ctx, tray, qt_app)
    ((snapshot_slot,), snapshot_kw) = ctx.poller.snapshot_changed.connect.call_args
    ((worker_slot,), worker_kw) = ctx.worker_poller.state_changed.connect.call_args
    ((gone_slot,), gone_kw) = ctx.poller.launcher_gone.connect.call_args
    assert worker_slot is snapshot_slot
    assert snapshot_kw == worker_kw == gone_kw == {"type": app.Qt.QueuedConnection}
    assert gone_slot is qt_app.quit
    assert callable(snapshot_slot)


def test_shutdown_order_and_static_disconnect(mocker):
    """Shutdown: both timers stop, a copied setup token cleared (6c security low: a quit during
    SETUP), both pollers told to stop, then each joined within one time limit (#708) and
    disconnected with the static QObject.disconnect (the instance form raises in PySide6);
    every step runs even if one fails."""
    calls = []
    ctx = mocker.Mock()
    timer = mocker.Mock()

    def stop_fails():
        calls.append("timer")
        raise RuntimeError("timer gone")

    timer.stop.side_effect = stop_fails
    stop_timer = mocker.Mock()
    stop_timer.stop.side_effect = lambda: calls.append("stop_timer")
    ctx.stop_event.set.side_effect = lambda: calls.append("stop")
    ctx.worker_poller.stop.side_effect = lambda: calls.append("stop worker")
    mocker.patch.object(app, "time", mocker.Mock(monotonic=mocker.Mock(side_effect=[10.0, 10.0, 11.0])))
    ctx.poller.join.side_effect = lambda timeout: calls.append(("join", timeout))
    ctx.worker_poller.join.side_effect = lambda timeout: calls.append(("join worker", timeout))
    disconnect = mocker.patch.object(app.QObject, "disconnect", side_effect=lambda p: calls.append("disconnect"))
    mocker.patch.object(app.clipboard, "clear_copied_token", side_effect=lambda: calls.append("clipboard"))
    app._shutdown(ctx, timer, stop_timer)
    assert calls == ["timer", "stop_timer", "clipboard", "stop", "stop worker",
                     ("join", 1.5), "disconnect", ("join worker", 0.5), "disconnect"]
    assert [c.args for c in disconnect.call_args_list] == [(ctx.poller,), (ctx.worker_poller,)]


def test_loopback_port(tmp_path):
    """The poller asks the manager's internal listener, as the settings file names it (#356)."""
    ini = tmp_path / "sethlans.ini"
    ini.write_text("[server]\nloopback_port = 9102\n", encoding="utf-8")
    assert app.read_loopback_port(ini) == 9102


def test_loopback_port_follows_the_manager_variables(tmp_path, monkeypatch):
    """#356: the manager's two environment variables move the tray's poll port too."""
    monkeypatch.delenv("SETHLANS_MANAGER_LOOPBACK_PORT", raising=False)
    monkeypatch.setenv("SETHLANS_MANAGER_WAITRESS_PORT_INTERNAL", "9201")
    assert app.read_loopback_port(tmp_path / "sethlans.ini") == 9201
    monkeypatch.setenv("SETHLANS_MANAGER_LOOPBACK_PORT", "9202")
    assert app.read_loopback_port(tmp_path / "sethlans.ini") == 9202
