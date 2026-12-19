# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The checkable "Start Sethlans when I log in" menu item (FR-AL-6).

The tick is the launcher's word (``Phase.start_at_login`` from ``launcher_state.json``), never
the tray's own guess. A click sends the opposite as a signed marker (``ipc.request_login_start``);
the launcher saves it, applies it and writes the state, and the next tick shows the result. With
no setting to show (``None``: not applicable here, or refused) the item is disabled and the
launcher's note is shown in the label (a menu hides tooltips) and kept as the tooltip.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu

from shared.tray import ipc
from shared.tray.menu_universal import reason_line
from shared.tray.phase import Phase

logger = logging.getLogger(__name__)

LOGIN_LABEL = "Start Sethlans when I log in"


def add_login_item(menu: QMenu, phase: Phase, data_dir: Path, before: Optional[QAction] = None) -> QAction:
    """Add the item for ``phase`` (module doc) ahead of ``before`` (at the end when ``None``); return it."""
    enabled = phase.start_at_login is not None
    note = phase.start_at_login_note
    label = f"{LOGIN_LABEL} ({reason_line(note)})" if note else LOGIN_LABEL  # a menu hides tooltips
    action = QAction(label, menu)
    menu.insertAction(before, action)
    action.setCheckable(True)
    action.setChecked(bool(phase.start_at_login))
    action.setEnabled(enabled and not ipc.marker_exists(data_dir, ipc.MARKER_LOGIN_START))
    if note:
        action.setToolTip(note)

    def on_toggle() -> None:
        try:
            ipc.request_login_start(data_dir, not phase.start_at_login)
        except Exception as exc:  # noqa: BLE001
            logger.warning("request_login_start failed: %s", exc)

    action.triggered.connect(on_toggle)
    return action
