# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""``shared/tray/menu_running.py``: the menu while Sethlans runs (#718, FR-LN-4)."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6", reason="PySide6 required for the tray")
pytest.importorskip("pytestqt", reason="pytest-qt required for qapp")

from shared.tray import ipc, menu_running, menu_section, reset_confirm  # noqa: E402
from shared.tray import worker_state as ws  # noqa: E402
from shared.tray.menu_running import RunningSection  # noqa: E402
from shared.tray.phase import Phase  # noqa: E402
from shared.tray.poller import ManagerSnapshot  # noqa: E402
from tests.unit.shared.tray.conftest import action, texts, tree  # noqa: E402

RUNNING = ManagerSnapshot(state="running", workers_online=3, jobs_queued=14, jobs_rendering=2, version="1.2.3")
MODES = ["manager_worker", "manager", "worker"]
WORKER_PORT_VARIABLES = ("SETHLANS_WORKER_UI_PORT", "SETHLANS_WORKER_CADDY_PUBLIC_TLS_PORT")


@pytest.fixture
def build(qapp, settings_dir, mocker, monkeypatch):
    """``build(mode, port, reason, **now)``: the section and its menu; ``now`` is what the pollers say."""
    monkeypatch.setenv(ipc.ENV_SECRET, "s")
    mocker.patch.object(menu_running, "get_version", return_value="9.9.9")

    def _build(mode="manager_worker", port=8080, reason=None, **now):
        now = SimpleNamespace(**{"snapshot": RUNNING, "worker": ws.RENDERING, **now})
        made = SimpleNamespace(now=now, notices=[], flag=threading.Event(), worker_restarts=[])
        made.section = RunningSection(
            settings_dir, Phase("RUNNING", port, reason, mode, start_at_login=True), made.flag, made.notices.append,
            get_snapshot=lambda: now.snapshot, get_worker_state=lambda: now.worker,
            on_worker_restart=lambda: made.worker_restarts.append(1))
        made.menu = made.section.build_qmenu()
        return made

    return _build


@pytest.fixture
def web(mocker):
    return mocker.patch.object(menu_section.webbrowser, "open")


def marker(settings_dir, name):
    payload = json.loads((settings_dir / name).read_text(encoding="utf-8"))
    return payload["action"], payload["target"]


@pytest.mark.parametrize(("mode", "expected"), [
    ("manager_worker", [
        "Sethlans is running", "Workers: 3   Rendering: 2   Queued: 14", "This computer: rendering", "---",
        "Open Sethlans", "Open worker page", "---",
        ("More", ["Restart manager", "Restart worker", ("Logs", ["Manager", "Worker", "Launcher"]),
                  "Start when I log in", "Reset setup...", "About Sethlans (v1.2.3)"]), "---",
        "Quit Sethlans"]),
    ("manager", [
        "Sethlans is running", "Workers: 3   Rendering: 2   Queued: 14", "---",
        "Open Sethlans", "---",
        ("More", ["Restart manager", ("Logs", ["Manager", "Launcher"]),
                  "Start when I log in", "Reset setup...", "About Sethlans (v1.2.3)"]), "---",
        "Quit Sethlans"]),
    ("worker", [
        "This computer: rendering", "---",
        "Open worker page", "---",
        ("More", ["Restart worker", ("Logs", ["Worker", "Launcher"]),
                  "Start when I log in", "Reset setup...", "About Sethlans (v9.9.9)"]), "---",
        "Quit Sethlans"]),
])
def test_the_menu_of_each_mode(build, mode, expected):
    """#718: the everyday items on top, the rest under More, one Quit; only the lines that apply. With no
    manager the version is the installed one."""
    assert tree(build(mode).menu) == expected


@pytest.mark.parametrize(("snapshot", "line", "counts"), [
    (ManagerSnapshot(state="starting"), "Sethlans is starting...", False),
    (ManagerSnapshot(state="stopped"), "The manager is stopped", False),
    (ManagerSnapshot(state="error", last_error="x" * 41), "Manager problem: " + "x" * 40, False),
    (RUNNING, "Sethlans is running", True),
])
def test_the_status_follows_the_manager(build, snapshot, line, counts):
    """#718, FR-LN-4: the first line in place, and the counts only while the manager is running."""
    made = build(snapshot=ManagerSnapshot(state="error") if counts else RUNNING)
    first, second = made.menu.actions()[:2]
    made.now.snapshot = snapshot
    made.section.refresh()
    assert (first.text(), second.isVisible()) == (line, counts)


def test_this_computer_follows_the_worker(build):
    """#718, #708: the worker's own words, the first letter small."""
    made = build("worker", worker=ws.STARTING)
    line = made.menu.actions()[0]
    assert line.text() == "This computer: starting..."
    made.now.worker = ws.RENDERING_PAUSED
    made.section.refresh()
    assert line.text() == "This computer: rendering (paused, takes no new jobs)"


def test_the_launchers_reason_is_on_top(build):
    """FR-LN-4: the launcher's RUNNING reason keeps its own line."""
    made = build(reason="The worker ended (exit code 1)")
    assert texts(made.menu)[:3] == ["The worker ended (exit code 1)", "---", "Sethlans is running"]


def test_the_version_before_the_managers_first_answer_is_the_installed_one(build):
    """#718: About never shows an empty version."""
    made = build(snapshot=ManagerSnapshot())
    about = action(made.menu, "About Sethlans (v9.9.9)")
    made.now.snapshot = RUNNING
    made.section.refresh()
    assert about.text() == "About Sethlans (v1.2.3)"


@pytest.mark.parametrize(("port", "opened"), [(8085, ["https://localhost:8085/"]), (None, [])])
def test_open_sethlans_uses_the_launchers_port(build, web, port, opened):
    """FR-LN-3, #718: the port from launcher_state.json; greyed out without one."""
    item = action(build(port=port).menu, "Open Sethlans")
    assert item.isEnabled() is (port is not None)
    item.trigger()
    assert [c.args[0] for c in web.call_args_list] == opened


@pytest.mark.parametrize(("env", "opened"), [
    ({}, ["https://localhost:8081/"]),
    ({"SETHLANS_WORKER_UI_PORT": "9001"}, ["https://localhost:9001/"]),
    ({"SETHLANS_WORKER_CADDY_PUBLIC_TLS_PORT": "9002"}, ["https://localhost:9002/"]),
    ({"SETHLANS_WORKER_UI_PORT": "no port"}, []),
])
def test_the_worker_page_is_https_on_the_workers_port(build, web, monkeypatch, env, opened):
    """#356: the port the launcher's health check uses, over HTTPS; an unusable port opens nothing."""
    for name in WORKER_PORT_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    action(build().menu, "Open worker page").trigger()
    assert [c.args[0] for c in web.call_args_list] == opened


def test_the_worker_page_follows_the_worker_config_file(build, web, monkeypatch, isolated_worker_identity):
    """#697: it opened 8081 when the worker's config.json names another port."""
    for name in WORKER_PORT_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    isolated_worker_identity.mkdir()
    (isolated_worker_identity / "config.json").write_text('{"worker": {"ui_port": 9003}}')
    action(build().menu, "Open worker page").trigger()
    web.assert_called_once_with("https://localhost:9003/")


@pytest.mark.parametrize(("name", "label"), [
    (ipc.MARKER_RESTART, "Restart manager"),
    (ipc.MARKER_RESTART_WORKER, "Restart worker"),
    (ipc.MARKER_RESET, "Reset setup..."),
    (ipc.MARKER_QUIT, "Quit Sethlans"),
])
def test_an_item_is_greyed_only_while_its_request_is_pending(build, settings_dir, name, label):
    """FR-RS-1, FR-CR-8: greyed while its marker waits for the launcher, and only that item."""
    made = build()
    labels = ["Restart manager", "Restart worker", "Reset setup...", "Quit Sethlans"]
    (settings_dir / name).write_text("{}", encoding="utf-8")
    made.section.refresh()
    assert [each for each in labels if not action(made.menu, each).isEnabled()] == [label]
    (settings_dir / name).unlink()
    made.section.refresh()
    assert action(made.menu, label).isEnabled()


def test_reset_opens_the_confirm_dialog(build, settings_dir, mocker):
    """FR-RS-1: Reset setup... asks first."""
    ask = mocker.patch.object(reset_confirm, "ask_reset")
    made = build()
    action(made.menu, "Reset setup...").trigger()
    ask.assert_called_once_with(settings_dir, made.notices.append)


@pytest.mark.parametrize("mode", MODES)
def test_quit_stops_everything_in_every_mode(build, settings_dir, mode):
    """#718: the one Quit asks for everything on this computer, also next to a worker."""
    made = build(mode)
    action(made.menu, "Quit Sethlans").trigger()
    assert marker(settings_dir, ipc.MARKER_QUIT) == ("quit", "all") and made.flag.is_set()


def test_each_restart_asks_for_its_own_part(build, settings_dir):
    """FR-CR-8: each restart writes its own marker; the worker's also starts its status over (#708)."""
    made = build()
    action(made.menu, "Restart manager").trigger()
    assert marker(settings_dir, ipc.MARKER_RESTART) == ("restart", "manager")
    assert not (settings_dir / ipc.MARKER_RESTART_WORKER).exists() and made.worker_restarts == []
    action(made.menu, "Restart worker").trigger()
    assert marker(settings_dir, ipc.MARKER_RESTART_WORKER) == ("restart_worker", "worker")
    assert made.worker_restarts == [1]


def test_a_click_that_cannot_be_passed_on_never_raises(build, web, mocker):
    """FR-LN-4: a full disk or a missing browser must not raise in a click handler (pytest-qt fails the
    test when one does)."""
    web.side_effect = OSError("no browser")
    mocker.patch.object(ipc, "_write_marker", side_effect=OSError("disk full"))
    made = build()
    for label in ("Open Sethlans", "Open worker page", "Restart manager", "Restart worker", "Quit Sethlans"):
        action(made.menu, label).trigger()
    assert made.worker_restarts == []


@pytest.mark.parametrize(("label", "where"), [
    ("Manager", "mgr/logs/manager.log"), ("Worker", "wrk/logs"), ("Launcher", "logs"),
])
def test_each_log_item_opens_its_own_place(build, mocker, monkeypatch, tmp_path, label, where):
    """#718, #357: the manager's log file, the worker's log folder, the launcher's log folder."""
    monkeypatch.setenv("SETHLANS_MANAGER_DATA_DIR", str(tmp_path / "mgr"))
    monkeypatch.setenv("SETHLANS_WORKER_DATA_DIR", str(tmp_path / "wrk"))
    opened = mocker.patch("shared.tray.menu_manager_helpers.open_path", return_value=True)
    action(build().menu, label).trigger()
    opened.assert_called_once_with(tmp_path / where)
