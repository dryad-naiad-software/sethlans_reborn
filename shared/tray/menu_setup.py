# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""The tray menus outside ``RUNNING`` (FR-LN-4).

:class:`SetupSection`, ``SETUP``::

    Sethlans setup is open
    <reason of the last failed start, when there is one>
    ---
    Open Setup / Copy Setup Token / View Logs / About Sethlans
    ---
    Quit Sethlans

:class:`StatusSection`, ``STARTING``, ``STOPPING``, ``FAILED``, and
``RUNNING`` when the settings file gives no mode::

    <header>                      (``phase.FAILED_TITLE`` in FAILED)
    <reason, when there is one>
    ---
    View Logs / Restart (FAILED only) / Reset setup... (RUNNING and FAILED only)
    Start when I log in (RUNNING and FAILED only) / About Sethlans
    ---
    Quit Sethlans

Copy Setup Token reads ``<settings>/setup/setup_token`` when clicked,
and only while the launcher is in ``SETUP``; the token is never logged
(FR-SEC-1), and is cleared from the clipboard after 60 s or when setup
closes (``clipboard.clear_token_later``). Setup never reopens on its own: Reset is behind the
confirm dialog (:mod:`shared.tray.reset_confirm`).
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from PySide6.QtWidgets import QMenu

from shared import settings_file
from shared.settings_file_io import read_owned_file
from shared.tray import launcher_state as ls
from shared.tray.clipboard import clear_token_later, copy_token_to_clipboard
from shared.tray.menu_login import add_login_item
from shared.tray.menu_section import Section, open_page
from shared.tray.menu_universal import (
    ABOUT_LABEL, QUIT_LABEL, RESET_LABEL, VIEW_LOGS_LABEL, add_action, add_label, reason_line,
)
from shared.tray.notifications import NotificationEvent
from shared.tray.phase import FAILED_TITLE

logger = logging.getLogger(__name__)

RESTART_LABEL = "Restart"
SETUP_PAGE_PATH = "/setup/"
_TOKEN_SHAPE = re.compile(r"^[A-Za-z0-9_-]{30,60}$")
_MAX_TOKEN_BYTES = 1024
HEADERS = {
    ls.SETUP: "Sethlans setup is open",
    ls.STARTING: "Sethlans is starting...",
    ls.STOPPING: "Sethlans is stopping...",
    ls.FAILED: FAILED_TITLE,
    ls.RUNNING: "Sethlans is running",
}


def read_setup_token(settings_dir: Path) -> str:
    """The setup token from ``<settings>/setup/setup_token``, or ``""``.

    Missing, unreadable, oversized, not ASCII or not token-shaped, or
    not a regular file this user owns (``read_owned_file``), all give ``""``. Never raises; never logs the token.
    """
    path = Path(settings_dir) / settings_file.SETUP_SUBDIR / settings_file.SETUP_TOKEN_NAME
    try:
        data = read_owned_file(path, _MAX_TOKEN_BYTES)
        token = data.decode("ascii").strip() if len(data) <= _MAX_TOKEN_BYTES else ""
    except Exception:  # noqa: BLE001 - missing, unreadable or not ASCII
        return ""
    return token if _TOKEN_SHAPE.match(token) else ""


class _TitledSection(Section):
    """What both menus share: the header, the reason, About, Quit."""

    def header_text(self) -> str:
        return HEADERS.get(self.phase.state, "Sethlans")

    def _add_header(self, menu: QMenu) -> None:
        add_label(menu, self.header_text())
        if self.phase.reason:
            add_label(menu, reason_line(self.phase.reason))
        menu.addSeparator()

    def _add_tail(self, menu: QMenu) -> None:
        add_action(menu, ABOUT_LABEL, self.on_about)
        menu.addSeparator()
        self._act_quit = add_action(menu, QUIT_LABEL, self.on_quit)


class SetupSection(_TitledSection):
    """The ``SETUP`` menu (module doc)."""

    def on_open_setup(self) -> None:
        if self.phase.port is not None:
            open_page(f"https://localhost:{self.phase.port}{SETUP_PAGE_PATH}")

    def on_copy_token(self) -> None:
        """Copy the token, only while the launcher is still in ``SETUP``."""
        if ls.read_launcher_state(self.data_dir).state != ls.SETUP:
            logger.info("Copy token skipped: setup is not open")
            return
        token = read_setup_token(self.data_dir)
        ok = bool(token) and copy_token_to_clipboard(token)
        logger.info("Copy setup token result: %s", ok)
        if ok:
            clear_token_later(token)
        if self._notify is not None:
            message = "Setup token copied to clipboard." if ok else "The setup token is not available."
            self._notify(NotificationEvent("Sethlans setup", message))

    def build_qmenu(self) -> QMenu:
        menu = QMenu()
        self._add_header(menu)
        add_action(menu, "Open Setup", self.on_open_setup).setEnabled(self.phase.port is not None)
        add_action(menu, "Copy Setup Token", self.on_copy_token)
        add_action(menu, VIEW_LOGS_LABEL, self.on_view_logs)
        self._add_tail(menu)
        self._menu = menu
        self.refresh()
        return menu


class StatusSection(_TitledSection):
    """``STARTING``, ``STOPPING``, ``FAILED``, or ``RUNNING`` with no mode."""

    def on_restart(self) -> None:
        """FAILED's Restart: start the whole mode again (target ``all``, FR-CR-8)."""
        self.request_restart("all")

    def build_qmenu(self) -> QMenu:
        menu = QMenu()
        self._add_header(menu)
        add_action(menu, VIEW_LOGS_LABEL, self.on_view_logs)
        if self.phase.state == ls.FAILED:
            self._act_restart = add_action(menu, RESTART_LABEL, self.on_restart)
        if self.phase.offers_reset:
            self._act_reset = add_action(menu, RESET_LABEL, self.on_reset)
        add_login_item(menu, self.phase, self.data_dir)
        self._add_tail(menu)
        self._menu = menu
        self.refresh()
        return menu
