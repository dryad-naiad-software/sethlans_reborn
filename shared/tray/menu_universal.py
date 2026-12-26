# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""QAction helpers shared by every tray menu.

* :func:`add_action` / :func:`add_label`: a clickable item, or a
  disabled line of text (headers, the reason).
* :func:`add_submenu`: a submenu that belongs to the menu it is in.
* The ``*_LABEL`` names: one wording for what several menus have (FR-LN-4).
* :func:`set_enabled`: tolerates an item that was not built.
"""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu

RESET_LABEL = "Reset setup..."
VIEW_LOGS_LABEL = "View Logs"
ABOUT_LABEL = "About Sethlans"
QUIT_LABEL = "Quit Sethlans"
REASON_CHARS = 100


def add_action(menu: QMenu, label: str, slot: Callable[[], None]) -> QAction:
    """Append a clickable item; ``slot`` runs on click."""
    action = menu.addAction(label)
    action.triggered.connect(slot)
    return action


def add_label(menu: QMenu, text: str) -> QAction:
    """Append a disabled line of text."""
    action = menu.addAction(text)
    action.setEnabled(False)
    return action


def add_submenu(menu: QMenu, title: str) -> QMenu:
    """Append a submenu. ``menu`` is its parent, so it lives as long as ``menu`` and is deleted with it."""
    submenu = QMenu(title, menu)
    menu.addMenu(submenu)
    return submenu


def reason_line(reason: str) -> str:
    """``reason`` short enough for one menu line (the full text is in the
    notification and the logs)."""
    return reason if len(reason) <= REASON_CHARS else reason[:REASON_CHARS - 3] + "..."


def set_enabled(action: Optional[QAction], enabled: bool) -> None:
    if action is not None:
        action.setEnabled(enabled)
