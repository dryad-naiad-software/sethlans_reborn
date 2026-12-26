# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""``shared/tray/app_phase.py``: the menu follows the launcher's state (FR-LN-4)."""

from __future__ import annotations

import gc
import threading
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6", reason="PySide6 required for the tray")
pytest.importorskip("pytestqt", reason="pytest-qt required for qapp")

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtWidgets import QSystemTrayIcon  # noqa: E402
from shiboken6 import isValid  # noqa: E402

from shared.tray import app_phase  # noqa: E402
from shared.tray.menu_running import RunningSection  # noqa: E402
from shared.tray.menu_setup import SetupSection, StatusSection  # noqa: E402
from shared.tray.phase import Phase  # noqa: E402
from shared.tray.poller import ManagerSnapshot  # noqa: E402
from shared.tray.worker_poller import WorkerPoller  # noqa: E402
from tests.unit.shared.tray.conftest import action, texts, write_finished_setup, write_launcher_state  # noqa: E402

BOTH = Phase("RUNNING", 8080, mode="manager_worker")


@pytest.fixture
def ctx(qapp, settings_dir):
    notices = []
    return SimpleNamespace(
        settings_dir=settings_dir, quit_flag=threading.Event(), notify=notices.append, notices=notices,
        current_snapshot=ManagerSnapshot, worker_poller=WorkerPoller(),  # never started here: nothing is asked
        current_worker_state=lambda: "idle", phase=Phase("STARTING"), section=None, menu=None,
    )


@pytest.mark.parametrize(("phase", "kind"), [
    (Phase("SETUP", 8080), SetupSection),
    (Phase("STARTING"), StatusSection),
    (Phase("FAILED", reason="x"), StatusSection),
    (Phase("RUNNING", 8080), StatusSection),  # no readable mode
    (Phase("RUNNING", 8080, mode="manager_worker"), RunningSection),
])
def test_one_section_per_phase(qapp, ctx, phase, kind):
    """FR-LN-4: the launcher state picks the menu."""
    assert type(app_phase.build_section(ctx, phase)) is kind


def test_submenus_live_as_long_as_their_menu(qapp, ctx, mocker):
    """#718: "More" and "Logs" belong to the menu: a garbage collection leaves them working, and they are
    deleted with it, one rebuild after it was replaced."""
    tray, opened = QSystemTrayIcon(), mocker.patch("shared.tray.menu_manager_helpers.open_path")
    app_phase.install(ctx, tray, BOTH)
    gc.collect()
    action(ctx.menu, "Launcher").trigger()
    opened.assert_called_once_with(ctx.settings_dir / "logs")

    submenus = [action(ctx.menu, title).menu() for title in ("More", "Logs")]
    app_phase.install(ctx, tray, Phase("STOPPING"))
    gc.collect()
    assert all(map(isValid, submenus))  # the replaced menu is kept until the next rebuild
    app_phase.install(ctx, tray, Phase("STARTING"))
    gc.collect()
    assert not any(map(isValid, submenus))


def test_an_open_menu_is_updated_in_place_and_closed_by_a_rebuild(qapp, ctx, mocker):
    """#718: a refresh leaves the open menu and submenus open; a rebuild closes them all."""
    tray, snapshot = QSystemTrayIcon(), ManagerSnapshot(state="running", workers_online=1)
    ctx.current_snapshot = lambda: snapshot
    app_phase.install(ctx, tray, BOTH)
    root, more, logs = ctx.menu, action(ctx.menu, "More").menu(), action(ctx.menu, "Logs").menu()
    root.popup(root.pos())
    for menu, title in ((root, "More"), (more, "Logs")):
        menu.setActiveAction(action(menu, title))
        qapp.sendEvent(menu, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier))
    assert [m.isVisible() for m in (root, more, logs)] == [True] * 3

    snapshot = ManagerSnapshot(state="running", workers_online=2)
    (ctx.settings_dir / ".restart_requested").write_text("{}", encoding="utf-8")
    app_phase.refresh_menu(ctx)
    assert texts(root)[1] == "Workers: 2   Rendering: 0   Queued: 0"
    assert not action(more, "Restart manager").isEnabled()
    assert ctx.menu is root and [m.isVisible() for m in (root, more, logs)] == [True] * 3

    app_phase.install(ctx, tray, Phase("STOPPING"))
    assert [m.isVisible() for m in (root, more, logs)] == [False] * 3


def test_tick_rebuilds_on_a_launcher_state_change(qapp, ctx, settings_dir):
    """6c: the tray follows launcher_state.json and setup_finished(); a change rebuilds the
    menu and gives the change's notification; no change keeps the menu."""
    tray = QSystemTrayIcon()
    app_phase.install(ctx, tray, Phase("STARTING"))
    first = ctx.menu
    app_phase.tick(ctx, tray)
    assert ctx.menu is first and ctx.notices == []

    write_launcher_state(settings_dir, "RUNNING")
    write_finished_setup(settings_dir, "worker")
    app_phase.tick(ctx, tray)
    assert ctx.phase == Phase("RUNNING", mode="worker")
    assert tray.contextMenu() is ctx.menu is not first
    assert "Open worker page" in texts(ctx.menu)
    assert [n.message for n in ctx.notices] == ["Sethlans is running."]


def test_a_start_gives_only_the_running_notice(qapp, ctx, settings_dir):
    """#689: no notice for a first phase STARTING; its reason is in the menu; reaching
    RUNNING gives "Sethlans is running." once."""
    tray = QSystemTrayIcon()
    app_phase.install(ctx, tray, Phase("STARTING", reason="Closing"))
    app_phase.first_notice(ctx)
    assert texts(ctx.menu)[:2] == ["Sethlans is starting...", "Closing"]
    write_launcher_state(settings_dir, "RUNNING")
    write_finished_setup(settings_dir, "worker")
    app_phase.tick(ctx, tray)
    app_phase.tick(ctx, tray)
    assert [n.message for n in ctx.notices] == ["Sethlans is running."]


def test_tick_never_raises(qapp, ctx, mocker):
    """The state timer must keep running whatever a read does."""
    mocker.patch.object(app_phase.phase_mod, "read_phase", side_effect=RuntimeError("boom"))
    app_phase.tick(ctx, QSystemTrayIcon())


@pytest.mark.parametrize(("state", "cleared"), [("STARTING", True), ("SETUP", False)])
def test_leaving_setup_clears_a_copied_token(qapp, ctx, settings_dir, mocker, state, cleared):
    """Security L2: when setup closes, a setup token still on the clipboard is cleared."""
    clear = mocker.patch.object(app_phase.clipboard, "clear_copied_token")
    tray = QSystemTrayIcon()
    app_phase.install(ctx, tray, Phase("SETUP", 8080))
    write_launcher_state(settings_dir, state, port=None if state == "STARTING" else 8081)
    app_phase.tick(ctx, tray)
    assert clear.called is cleared
