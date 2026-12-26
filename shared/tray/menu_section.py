# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""What the menu of every phase shares (FR-LN-4).

:class:`Section` holds the settings folder, the phase and the callbacks
every menu can use: the launcher's logs, Reset, About, Quit. A click
callback takes no argument (``QAction.triggered``) and never raises.

``build_qmenu()`` of a subclass builds the whole menu for its phase, and
``refresh()`` then changes that menu's items in place, open or not.
"""

from __future__ import annotations

import logging
import threading
import webbrowser
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu

from shared.tray import ipc, reset_confirm
from shared.tray.about import show_about_dialog
from shared.tray.menu_manager_helpers import open_launcher_logs
from shared.tray.menu_universal import set_enabled
from shared.tray.notifications import NotificationEvent
from shared.tray.phase import Phase

logger = logging.getLogger(__name__)

Notify = Optional[Callable[[NotificationEvent], None]]


def open_page(url: str) -> None:
    """Open ``url`` in the browser; never raises."""
    try:
        webbrowser.open(url)
    except Exception as exc:  # noqa: BLE001
        logger.warning("webbrowser.open failed: %s", exc)


class Section:
    """One phase's menu: its state and the shared callbacks (module doc)."""

    def __init__(self, settings_dir: Path, phase: Phase, quit_requested_flag: threading.Event,
                 notify: Notify = None) -> None:
        self.data_dir = Path(settings_dir)
        self.phase = phase
        self.quit_flag = quit_requested_flag
        self._notify = notify
        self._menu: Optional[QMenu] = None
        self._act_quit: Optional[QAction] = None
        self._act_reset: Optional[QAction] = None
        self._act_restart: Optional[QAction] = None

    def on_view_logs(self) -> None:
        open_launcher_logs(self.data_dir)

    def on_reset(self) -> None:
        reset_confirm.ask_reset(self.data_dir, self._notify)

    def on_about(self) -> None:
        show_about_dialog(self._menu)

    def on_quit(self) -> None:
        """Quit Sethlans: everything on this computer stops, in every mode."""
        self.quit_flag.set()
        try:
            ipc.request_quit(self.data_dir, target="all")
        except Exception as exc:  # noqa: BLE001
            logger.warning("request_quit(all) failed: %s", exc)

    def request_restart(self, target: str) -> None:
        """Ask the launcher to restart ``target`` (``"manager"`` or ``"all"``)."""
        try:
            ipc.request_restart(self.data_dir, target=target)
        except Exception as exc:  # noqa: BLE001
            logger.warning("request_restart(%s) failed: %s", target, exc)

    def build_qmenu(self) -> QMenu:
        raise NotImplementedError

    def refresh(self) -> None:
        """Grey out Quit / Reset / Restart while their request is in flight."""
        set_enabled(self._act_quit, not ipc.marker_exists(self.data_dir, ipc.MARKER_QUIT))
        set_enabled(self._act_reset, not ipc.marker_exists(self.data_dir, ipc.MARKER_RESET))
        set_enabled(self._act_restart, not ipc.marker_exists(self.data_dir, ipc.MARKER_RESTART))
