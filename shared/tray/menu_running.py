# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""The tray menu while Sethlans runs, with a manager and a worker (#718)::

    <the launcher's reason, when there is one, and a separator>
    Sethlans is running
    Workers: 3   Rendering: 2   Queued: 14     (while the manager answers)
    This computer: rendering                   (worker_state.TEXTS)
    ---
    Open Sethlans / Open worker page
    ---
    More > Restart manager / Restart worker / Logs > Manager / Worker / Launcher
           Start when I log in / Reset setup... / About Sethlans (v1.2.3)
    ---
    Quit Sethlans

A computer that runs only one of the two gets the same menu with only
the lines that apply to it (``phase.manager``, ``phase.worker``).

Open Sethlans uses the launcher's port (``launcher_state.json``). Open
worker page opens the worker page, HTTPS through the worker's Caddy, on
the port the worker is set to (``shared.loopback_port.worker_page_port``:
8081 unless the environment or the worker's config files name another).

The two submenus are children of the menu itself, so they live and end
with it. ``refresh()`` changes texts, visibility and greying in place.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu

from shared.loopback_port import worker_page_port
from shared.tray import ipc, worker_state
from shared.tray.menu_login import add_login_item
from shared.tray.menu_manager_helpers import open_manager_log, open_worker_logs
from shared.tray.menu_section import Notify, Section, open_page
from shared.tray.menu_universal import (
    ABOUT_LABEL, QUIT_LABEL, RESET_LABEL, add_action, add_label, add_submenu, reason_line, set_enabled,
)
from shared.tray.phase import Phase
from shared.tray.poller import ManagerSnapshot
from shared.version import get_version

logger = logging.getLogger(__name__)

PROBLEM_CHARS = 40
MANAGER_LINES = {
    "starting": "Sethlans is starting...",
    "running": "Sethlans is running",
    "stopped": "The manager is stopped",
}


class RunningSection(Section):
    """The whole ``RUNNING`` menu, for any mode (module doc)."""

    def __init__(
        self,
        settings_dir: Path,
        phase: Phase,
        quit_requested_flag: threading.Event,
        notify: Notify = None,
        *,
        get_snapshot: Callable[[], ManagerSnapshot],
        get_worker_state: Callable[[], str],
        on_worker_restart: Callable[[], None],
    ) -> None:
        super().__init__(settings_dir, phase, quit_requested_flag, notify)
        self._get_snapshot = get_snapshot
        self._get_worker_state = get_worker_state
        self._on_worker_restart = on_worker_restart
        # The items refresh() changes; None for one this mode does not have.
        self._act_manager: Optional[QAction] = None
        self._act_counts: Optional[QAction] = None
        self._act_worker: Optional[QAction] = None
        self._act_restart_worker: Optional[QAction] = None
        self._act_about: Optional[QAction] = None

    # ---- click callbacks ----
    def on_open_sethlans(self) -> None:
        if self.phase.port is not None:
            open_page(f"https://localhost:{self.phase.port}/")

    def on_open_worker_page(self) -> None:
        try:
            port = worker_page_port()
        except ValueError as exc:  # the launcher reports the same bad value
            logger.warning("Cannot open the worker page: %s", exc)
            return
        open_page(f"https://localhost:{port}/")

    def on_restart_manager(self) -> None:
        self.request_restart("manager")

    def on_restart_worker(self) -> None:
        try:
            ipc.request_restart_worker(self.data_dir)
        except Exception as exc:  # noqa: BLE001
            logger.warning("request_restart_worker failed: %s", exc)
            return
        self._on_worker_restart()

    # ---- texts ----
    def manager_line(self) -> str:
        snap = self._get_snapshot()
        if snap.state == "error":
            return f"Manager problem: {snap.last_error[:PROBLEM_CHARS]}"
        return MANAGER_LINES[snap.state]

    def counts_line(self) -> str:
        snap = self._get_snapshot()
        return f"Workers: {snap.workers_online}   Rendering: {snap.jobs_rendering}   Queued: {snap.jobs_queued}"

    def worker_line(self) -> str:
        text = worker_state.TEXTS[self._get_worker_state()]
        return f"This computer: {text[:1].lower()}{text[1:]}"

    def about_text(self) -> str:
        """The manager's own version; before its first answer, and with no manager, the installed one."""
        version = self._get_snapshot().version if self.phase.manager else ""
        return f"{ABOUT_LABEL} (v{version or get_version()})"

    # ---- menu construction ----
    def build_qmenu(self) -> QMenu:
        """Build a fresh QMenu; ``refresh`` then works on its items."""
        menu = QMenu()
        self._add_status(menu)
        menu.addSeparator()
        if self.phase.manager:
            add_action(menu, "Open Sethlans", self.on_open_sethlans).setEnabled(self.phase.port is not None)
        if self.phase.worker:
            add_action(menu, "Open worker page", self.on_open_worker_page)
        menu.addSeparator()
        self._add_more(add_submenu(menu, "More"))
        menu.addSeparator()
        self._act_quit = add_action(menu, QUIT_LABEL, self.on_quit)
        self._menu = menu
        self.refresh()
        return menu

    def _add_status(self, menu: QMenu) -> None:
        if self.phase.reason:
            add_label(menu, reason_line(self.phase.reason))
            menu.addSeparator()
        if self.phase.manager:
            self._act_manager = add_label(menu, "")
            self._act_counts = add_label(menu, "")
        if self.phase.worker:
            self._act_worker = add_label(menu, "")

    def _add_more(self, more: QMenu) -> None:
        if self.phase.manager:
            self._act_restart = add_action(more, "Restart manager", self.on_restart_manager)
        if self.phase.worker:
            self._act_restart_worker = add_action(more, "Restart worker", self.on_restart_worker)
        logs = add_submenu(more, "Logs")
        if self.phase.manager:
            add_action(logs, "Manager", open_manager_log)
        if self.phase.worker:
            add_action(logs, "Worker", open_worker_logs)
        add_action(logs, "Launcher", self.on_view_logs)
        add_login_item(more, self.phase, self.data_dir)
        self._act_reset = add_action(more, RESET_LABEL, self.on_reset)
        self._act_about = add_action(more, "", self.on_about)

    def refresh(self) -> None:
        """The status lines and the version, and Restart / Reset / Quit greyed out while in flight."""
        if self._menu is None:
            return
        super().refresh()
        if self.phase.manager:
            self._act_manager.setText(self.manager_line())
            self._act_counts.setText(self.counts_line())
            self._act_counts.setVisible(self._get_snapshot().state == "running")
        if self.phase.worker:
            self._act_worker.setText(self.worker_line())
        set_enabled(self._act_restart_worker, not ipc.marker_exists(self.data_dir, ipc.MARKER_RESTART_WORKER))
        self._act_about.setText(self.about_text())
