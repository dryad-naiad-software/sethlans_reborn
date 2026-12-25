# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""``shared/tray/menu_worker.py``: the RUNNING worker section (FR-LN-4)."""

from __future__ import annotations

import json
import threading

import pytest

pytest.importorskip("PySide6", reason="PySide6 required for the tray")
pytest.importorskip("pytestqt", reason="pytest-qt required for qapp")

from shared.tray import ipc, menu_worker  # noqa: E402
from shared.tray.menu_worker import WorkerSection  # noqa: E402
from tests.unit.shared.tray.conftest import action, texts  # noqa: E402


@pytest.mark.parametrize(("worker_only", "expected"), [
    (True, ["[Worker] Starting...", "---", "Open Sethlans Status", "Restart Worker", "View Worker Logs", "View Logs",
            "Reset setup...", "About Sethlans", "Quit Sethlans"]),
    (False, ["[Worker] Starting...", "---", "Open Sethlans Status", "Restart Worker", "View Worker Logs", "Quit Sethlans"]),
])
def test_worker_menu_items(qapp, settings_dir, worker_only, expected):
    """FR-LN-4, FR-CR-8: both menus get Restart Worker; the worker-only menu gets View Logs and Reset setup...; next to the
    manager section they are the manager section's."""
    section = WorkerSection(settings_dir, threading.Event(), worker_only=worker_only)
    menu = section.build_qmenu()
    assert texts(menu) == expected


def test_status_page_is_https(qapp, settings_dir, mocker):
    """The worker page is served over HTTPS by the worker's Caddy on 8081 (never plain HTTP)."""
    browser = mocker.patch.object(menu_worker.webbrowser, "open")
    section = WorkerSection(settings_dir, threading.Event())
    menu = section.build_qmenu()
    action(menu, "Open Sethlans Status").trigger()
    browser.assert_called_once_with("https://localhost:8081/")


@pytest.mark.parametrize(("env", "port"), [
    ("SETHLANS_WORKER_UI_PORT", 9001),
    ("SETHLANS_WORKER_CADDY_PUBLIC_TLS_PORT", 9002),
])
def test_status_page_follows_the_worker_port_variables(qapp, settings_dir, mocker, monkeypatch, env, port):
    """#356: Open Sethlans Status uses the port the launcher's health check uses."""
    monkeypatch.delenv("SETHLANS_WORKER_UI_PORT", raising=False)
    monkeypatch.delenv("SETHLANS_WORKER_CADDY_PUBLIC_TLS_PORT", raising=False)
    monkeypatch.setenv(env, str(port))
    browser = mocker.patch.object(menu_worker.webbrowser, "open")
    section = WorkerSection(settings_dir, threading.Event())
    action(section.build_qmenu(), "Open Sethlans Status").trigger()
    browser.assert_called_once_with(f"https://localhost:{port}/")


def test_status_page_follows_the_worker_config_file(qapp, settings_dir, mocker, monkeypatch, isolated_worker_identity):
    """#697: Open Sethlans Status opened 8081 when the worker's config.json names another port."""
    for name in ("SETHLANS_WORKER_UI_PORT", "SETHLANS_WORKER_CADDY_PUBLIC_TLS_PORT"):
        monkeypatch.delenv(name, raising=False)
    isolated_worker_identity.mkdir()
    (isolated_worker_identity / "config.json").write_text('{"worker": {"ui_port": 9003}}')
    browser = mocker.patch.object(menu_worker.webbrowser, "open")
    section = WorkerSection(settings_dir, threading.Event())
    action(section.build_qmenu(), "Open Sethlans Status").trigger()
    browser.assert_called_once_with("https://localhost:9003/")


def test_view_worker_logs_opens_the_worker_log_folder(qapp, settings_dir, mocker, monkeypatch, tmp_path):
    """#357: View Worker Logs opens <worker data folder>/logs."""
    monkeypatch.setenv("SETHLANS_WORKER_DATA_DIR", str(tmp_path / "wrk"))
    opened = mocker.patch("shared.tray.menu_manager_helpers.open_path", return_value=True)
    section = WorkerSection(settings_dir, threading.Event())
    action(section.build_qmenu(), "View Worker Logs").trigger()
    opened.assert_called_once_with(tmp_path / "wrk" / "logs")


def test_quit_writes_to_the_settings_folder(qapp, settings_dir, monkeypatch):
    """Quit Sethlans stops everything (target all), with the marker in the settings
    folder the launcher reads, whatever the worker's data folder."""
    monkeypatch.setenv(ipc.ENV_SECRET, "s")
    flag = threading.Event()
    section = WorkerSection(settings_dir, flag, worker_only=True)
    menu = section.build_qmenu()
    action(menu, "Quit Sethlans").trigger()
    payload = json.loads((settings_dir / ipc.MARKER_QUIT).read_text(encoding="utf-8"))
    assert (payload["target"], flag.is_set()) == ("all", True)
    section.refresh()
    assert not action(menu, "Quit Sethlans").isEnabled()


def test_reset_opens_the_confirm_dialog(qapp, settings_dir, mocker):
    """FR-RS-1: the worker-only Reset setup... asks first."""
    ask = mocker.patch.object(menu_worker.reset_confirm, "ask_reset")
    section = WorkerSection(settings_dir, threading.Event(), worker_only=True)
    menu = section.build_qmenu()
    action(menu, "Reset setup...").trigger()
    ask.assert_called_once_with(settings_dir, None)


def test_restart_worker_writes_its_own_marker_and_greys_out(qapp, settings_dir, monkeypatch):
    """FR-CR-8: Restart Worker writes the worker's own marker (not the manager's) and is greyed out
    while it waits for the launcher."""
    monkeypatch.setenv(ipc.ENV_SECRET, "s")
    section = WorkerSection(settings_dir, threading.Event())
    menu = section.build_qmenu()
    action(menu, "Restart Worker").trigger()
    payload = json.loads((settings_dir / ipc.MARKER_RESTART_WORKER).read_text(encoding="utf-8"))
    assert (payload["action"], payload["target"], (settings_dir / ipc.MARKER_RESTART).exists()) == (
        "restart_worker", "worker", False)
    section.refresh()
    assert not action(menu, "Restart Worker").isEnabled()
