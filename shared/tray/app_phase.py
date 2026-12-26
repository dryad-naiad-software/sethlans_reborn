# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Build the tray menu for the phase, and follow the launcher (FR-LN-4).

:func:`tick` runs on the tray's state QTimer (GUI thread): it reads the
phase (``phase.read_phase``: ``launcher_state.json`` and
``setup_finished()``), and when it changed shows the change's
notification and installs a freshly built menu (leaving ``SETUP`` also
clears a copied setup token from the clipboard); then it refreshes the
menu in place (in-flight greying, the status lines).
:func:`first_notice` gives the first phase's notification once the tray
is shown (none on a normal start, whose first phase is ``STARTING``).

One section builds the whole menu of a phase:

* ``SETUP``: :class:`~shared.tray.menu_setup.SetupSection`;
* ``RUNNING`` in a mode: :class:`~shared.tray.menu_running.RunningSection`,
  with the lines that apply to the mode;
* anything else (``STARTING``, ``STOPPING``, ``FAILED``, ``RUNNING``
  with no readable mode):
  :class:`~shared.tray.menu_setup.StatusSection`.

The worker poller asks only while the phase has a worker (:func:`install`
tells it); a restart of the worker or of everything starts its state over.

No QAction is reused across a rebuild. ``ctx`` is duck-typed (see
``app._TrayContext``) so tests can pass a simple stand-in.
"""

from __future__ import annotations

import logging

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QSystemTrayIcon

from shared.tray import clipboard, icons
from shared.tray import launcher_state as ls
from shared.tray import phase as phase_mod
from shared.tray.menu_running import RunningSection
from shared.tray.menu_section import Section
from shared.tray.menu_setup import SetupSection, StatusSection
from shared.tray.phase import Phase

logger = logging.getLogger(__name__)


def build_section(ctx, phase: Phase) -> Section:
    """The section that builds the menu for ``phase`` (module doc)."""
    common = (ctx.settings_dir, phase, ctx.quit_flag, ctx.notify)
    if phase.state == ls.SETUP:
        return SetupSection(*common)
    if not (phase.manager or phase.worker):
        return StatusSection(*common)
    return RunningSection(*common, get_snapshot=ctx.current_snapshot, get_worker_state=ctx.current_worker_state,
                          on_worker_restart=ctx.worker_poller.restart_asked)


def install(ctx, tray: QSystemTrayIcon, phase: Phase) -> None:
    """Build the menu for ``phase`` and give it to the tray."""
    ctx.worker_poller.follow(phase.worker)  # first, so the new menu starts from its fresh state
    section = build_section(ctx, phase)
    menu = section.build_qmenu()
    tray.setContextMenu(menu)
    # The old menu is closed (an open submenu closes with it), and kept until the
    # next rebuild, so it is never deleted while it is open or still the tray's.
    old = getattr(ctx, "menu", None)
    if old is not None:
        old.hide()
    ctx.previous_menu = old
    ctx.phase, ctx.section, ctx.menu = phase, section, menu
    refresh_icon(ctx, tray)


def refresh_icon(ctx, tray: QSystemTrayIcon) -> None:
    """With a manager the icon follows the manager alone; on a worker-only machine, the worker."""
    try:
        manager = ctx.current_snapshot().state if ctx.phase.manager else None
        worker = ctx.current_worker_state() if ctx.phase.worker and not ctx.phase.manager else None
        tray.setIcon(QIcon(icons.get_icon(manager, worker)))
    except Exception:  # noqa: BLE001
        logger.exception("Failed to refresh tray icon")


def refresh_menu(ctx) -> None:
    """Update the menu in place, open or not; never raises."""
    if ctx.section is None:
        return
    try:
        ctx.section.refresh()
    except Exception:  # noqa: BLE001
        logger.exception("%s.refresh failed", type(ctx.section).__name__)


def first_notice(ctx) -> None:
    """The notification for the tray's first phase, a change from ``phase.NO_PHASE``."""
    notice = phase_mod.edge_notice(phase_mod.NO_PHASE, ctx.phase)
    if notice is not None:
        ctx.notify(notice)


def tick(ctx, tray: QSystemTrayIcon) -> None:
    """Follow the launcher: rebuild on a phase change, then refresh. Never raises."""
    try:
        nxt = phase_mod.read_phase(ctx.settings_dir)
        if nxt != ctx.phase:
            logger.info("Tray phase: %s -> %s", ctx.phase.state, nxt.state)
            notice = phase_mod.edge_notice(ctx.phase, nxt)
            if ctx.phase.state == ls.SETUP and nxt.state != ls.SETUP:
                clipboard.clear_copied_token()  # the token is no longer good
            install(ctx, tray, nxt)
            if notice is not None:
                ctx.notify(notice)
        refresh_menu(ctx)
    except Exception:  # noqa: BLE001 - keep the timer alive
        logger.exception("Tray state tick failed")
