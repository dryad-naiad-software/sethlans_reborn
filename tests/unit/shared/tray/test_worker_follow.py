# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""The worker's line and the icon follow the worker (#708): the poller, the phase, the menu and the
shutdown together, with only the request replaced."""

from __future__ import annotations

import threading

import pytest

pytest.importorskip("PySide6", reason="PySide6 required for the tray")
pytest.importorskip("pytestqt", reason="pytest-qt required for qapp")

from PySide6.QtWidgets import QSystemTrayIcon  # noqa: E402

from shared.stop_limits import TRAY_GRACE_SECONDS  # noqa: E402
from shared.tray import app, app_phase, ipc  # noqa: E402
from shared.tray import worker_state as ws  # noqa: E402
from shared.tray.phase import Phase  # noqa: E402
from shared.tray.poller import ManagerSnapshot, QtStatePoller  # noqa: E402
from shared.tray.worker_poller import WorkerPoller  # noqa: E402
from tests.unit.shared.tray.conftest import action, texts  # noqa: E402

WORKER_ONLY = Phase("RUNNING", mode="worker")
BOTH = Phase("RUNNING", 8080, mode="manager_worker")
RENDERING = {"worker": {"manager_state": "accepted", "paused": False, "boot_id": "a"}, "active_jobs": [{}]}


@pytest.fixture
def ctx(qapp, settings_dir, monkeypatch, mocker):
    monkeypatch.setenv(ipc.ENV_SECRET, "s")
    mocker.patch.object(app.clipboard, "clear_copied_token")
    made = app._TrayContext()
    made.poller = QtStatePoller("http://127.0.0.1:1/", made.stop_event, made.quit_flag)  # never started
    made.worker_poller = WorkerPoller()
    yield made
    made.worker_poller.stop()
    made.worker_poller.join(5)


@pytest.fixture
def icons_asked(mocker):
    return mocker.spy(app_phase.icons, "get_icon")


def test_a_state_from_the_thread_reaches_the_menu_and_the_icon(ctx, qtbot, qapp, mocker, icons_asked):
    """#708: the line always said idle. The thread's signal is queued, so the menu and the icon
    are changed on the GUI thread, and the shutdown ends the thread."""
    mocker.patch.object(ctx.worker_poller, "_fetch", return_value=RENDERING)
    threads = []
    refresh = app_phase.refresh_icon
    mocker.patch.object(app_phase, "refresh_icon",
                        side_effect=lambda *args: (threads.append(threading.current_thread()), refresh(*args)))
    tray = QSystemTrayIcon()
    app_phase.install(ctx, tray, WORKER_ONLY)
    app._connect_poller(ctx, tray, qapp)
    assert texts(ctx.menu)[0] == "This computer: starting..." and icons_asked.call_args.args == (None, ws.STARTING)

    ctx.worker_poller.start()
    qtbot.waitUntil(lambda: texts(ctx.menu)[0] == "This computer: rendering", timeout=10_000)

    assert icons_asked.call_args.args == (None, ws.RENDERING)
    assert set(threads) == {threading.main_thread()}
    app._shutdown(ctx)
    assert not ctx.worker_poller._thread.is_alive()


@pytest.mark.parametrize(("manager", "expected"), [("running", ("running", None)), ("error", ("error", None))])
def test_with_a_manager_the_icon_follows_the_manager_alone(ctx, icons_asked, manager, expected):
    """#708: on a machine with both, a worker that renders does not hide a manager that is down."""
    ctx.poller._snapshot = ManagerSnapshot(state=manager)
    ctx.worker_poller.follow(True)
    ctx.worker_poller._state = ws.RENDERING
    app_phase.install(ctx, QSystemTrayIcon(), BOTH)
    assert icons_asked.call_args.args == expected
    assert "This computer: rendering" in texts(ctx.menu)


def test_restart_worker_starts_the_line_over(ctx, mocker):
    """#708: no old "Rendering" after a click; a click that could not be passed on changes nothing."""
    app_phase.install(ctx, QSystemTrayIcon(), WORKER_ONLY)
    ctx.worker_poller._state = ws.RENDERING
    failing = mocker.patch.object(ipc, "request_restart_worker", side_effect=OSError("disk full"))
    action(ctx.menu, "Restart worker").trigger()
    assert ctx.current_worker_state() == ws.RENDERING
    mocker.stop(failing)
    action(ctx.menu, "Restart worker").trigger()
    app_phase.refresh_menu(ctx)
    assert texts(ctx.menu)[0] == "This computer: starting..."


def test_a_restart_of_everything_starts_the_line_over(ctx):
    """#708: the phase without a worker in between ends the old state; the same phase again keeps it."""
    tray = QSystemTrayIcon()
    app_phase.install(ctx, tray, WORKER_ONLY)
    ctx.worker_poller._state = ws.RENDERING
    app_phase.install(ctx, tray, Phase("RUNNING", mode="worker", reason="something new"))
    assert "This computer: rendering" in texts(ctx.menu)
    app_phase.install(ctx, tray, Phase("STARTING", mode="worker"))
    app_phase.install(ctx, tray, WORKER_ONLY)
    assert texts(ctx.menu)[0] == "This computer: starting..."


def test_the_shutdown_does_not_wait_for_a_request_that_hangs(ctx, mocker, monkeypatch):
    """#708: the launcher gives the tray 2 s; the pollers get less, together."""
    assert app.STOP_POLL_MS / 1000 + app.JOIN_SECONDS < TRAY_GRACE_SECONDS
    asked, release = threading.Event(), threading.Event()
    mocker.patch.object(ctx.worker_poller, "_fetch", side_effect=lambda: (asked.set(), release.wait(10)))
    monkeypatch.setattr(app, "JOIN_SECONDS", 0.01)
    ctx.worker_poller.follow(True)
    ctx.worker_poller.start()
    try:
        assert asked.wait(10)
        app._shutdown(ctx)
        assert ctx.worker_poller._thread.is_alive()  # left behind, a daemon thread
    finally:
        release.set()
