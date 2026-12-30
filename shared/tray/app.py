# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""PySide6 tray bootstrap (FR-LN-4).

The tray follows the launcher: a state QTimer (GUI thread) runs
``app_phase.tick`` each second, which reads ``launcher_state.json`` and
``setup_finished()`` and rebuilds the menu when the phase changed. The
launcher's state is the source of truth; the tray never decides it.

The :class:`QtStatePoller` thread polls the manager's loopback status
for the menu's status lines, and watches the launcher process
(``launcher_gone`` quits the tray). It runs in every mode, so a
worker-only tray also exits with its launcher. Its own notifications
are not shown: the launcher's state and reason give them
(``phase.edge_notice``).

The first phase's notification, if it has one (none for ``STARTING``,
``app_phase.first_notice``), is shown once the event loop runs, after
the tray icon is shown.

The :class:`WorkerPoller` thread asks the worker page's status for the
"This computer" line and, on a worker-only machine, the icon (#708); it asks only
while the phase has a worker (``app_phase.install``).

A stop signal (``handle_stop_signal``, installed by ``shared.run_tray``
for SIGINT and SIGTERM) only sets a flag; the stop timer
(:data:`STOP_POLL_MS`, GUI thread) sees it and calls ``app.quit()``, so
``app.exec()`` returns and the shutdown below runs. (``sys.exit`` from the
handler, which runs inside a Qt slot during ``exec()``, would end the
process without it.) This covers the launcher's ``terminate()`` on POSIX
(SIGTERM) and Ctrl+C. On Windows ``terminate()`` is ``TerminateProcess``,
which no code in the tray can see, so nothing runs there.

Shutdown after ``app.exec()``: the two timers stop, a setup token this tray
copied leaves the clipboard (``clipboard.clear_copied_token``), then
both pollers are told to stop and joined, together at most
:data:`JOIN_SECONDS`, then ``QObject.disconnect(poller)`` for each (the
static form; the zero-arg instance form raises ``TypeError`` in PySide6).
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from shared.loopback_port import internal_port
from shared.settings_file import get_settings_dir, settings_path
from shared import launcher_watch, outside_env
from shared.tray import app_phase, clipboard, mac_accessory, notifications, worker_state
from shared.tray import launcher_state as ls
from shared.tray.menu_section import Section
from shared.tray.notifications import NotificationEvent
from shared.tray.phase import Phase, read_phase
from shared.tray.poller import ManagerSnapshot, QtStatePoller
from shared.tray.worker_poller import WorkerPoller

logger = logging.getLogger(__name__)

STATE_POLL_MS = 1000
# Well inside the launcher's grace for the tray (cascade.TRAY_GRACE_SECONDS, 2 s).
STOP_POLL_MS = 200
# For both pollers together, inside the same grace. A request under way can take longer: its timeout is
# for each step (connect, handshake, each read). Both are daemon threads, so it does not keep the tray alive.
JOIN_SECONDS = 1.5
_TOOLTIP = "Sethlans"
_stop_requested = False  # set only by handle_stop_signal; read on the GUI thread


def handle_stop_signal(signum, frame) -> None:
    """Signal handler: ask the tray to stop. Sets a flag only (module doc)."""
    del signum, frame
    global _stop_requested
    _stop_requested = True


def quit_if_stop_requested(app) -> None:
    """Stop timer slot: quit the event loop once a stop signal came."""
    if _stop_requested:
        logger.info("Tray received a stop signal; shutting down")
        app.quit()


def read_loopback_port(ini: Path) -> int:
    """The manager's loopback status port, from the reader the manager uses (issue #356).

    ``shared.loopback_port.internal_port``: the two environment variables, then the settings
    file, else 8088; a value that is not a port number (1..65535) is logged and skipped.
    """
    return internal_port(ini)


def _configure_logging() -> None:
    try:
        from launcher.logging_setup import configure as _cfg_log
        _cfg_log("tray", data_dir=get_settings_dir())
    except Exception:  # noqa: BLE001
        logging.basicConfig(level=logging.DEBUG)


class _TrayContext:
    """The tray's state: the phase, its section and menu, the pollers."""

    def __init__(self) -> None:
        self.settings_dir = get_settings_dir()
        self.stop_event = threading.Event()
        self.quit_flag = threading.Event()
        self.tray: Optional[QSystemTrayIcon] = None
        self.poller: Optional[QtStatePoller] = None
        self.worker_poller: Optional[WorkerPoller] = None
        self.phase = Phase(ls.DEFAULT_STATE.state)
        self.section: Optional[Section] = None
        self.menu = None
        self.previous_menu = None

    def current_snapshot(self) -> ManagerSnapshot:
        if self.poller is None:
            return ManagerSnapshot()
        return self.poller.snapshot

    def current_worker_state(self) -> str:
        return worker_state.STARTING if self.worker_poller is None else self.worker_poller.state

    def notify(self, event: NotificationEvent) -> None:
        notifications.dispatch(self.tray, event)


def _connect_poller(ctx: _TrayContext, tray: QSystemTrayIcon, app: QApplication) -> None:
    """Snapshots and the worker's state refresh the icon and the menu; ``launcher_gone`` quits."""

    def on_change(*_snapshot) -> None:  # the menu reads the current values from ctx
        app_phase.refresh_icon(ctx, tray)
        app_phase.refresh_menu(ctx)

    ctx.poller.snapshot_changed.connect(on_change, type=Qt.QueuedConnection)
    ctx.worker_poller.state_changed.connect(on_change, type=Qt.QueuedConnection)
    ctx.poller.launcher_gone.connect(app.quit, type=Qt.QueuedConnection)


def _guarded(what: str, step, *args, **kwargs) -> None:
    try:
        step(*args, **kwargs)
    except Exception:  # noqa: BLE001
        logger.exception("%s failed during shutdown", what)


def _shutdown(ctx: _TrayContext, timer: Optional[QTimer] = None, stop_timer: Optional[QTimer] = None) -> None:
    """Stop the timers, clear a copied token, stop the pollers; each step guarded; never raises."""
    for name, each in (("timer", timer), ("stop_timer", stop_timer)):
        if each is not None:
            _guarded(f"{name}.stop()", each.stop)
    _guarded("clear_copied_token()", clipboard.clear_copied_token)  # a quit during SETUP
    _guarded("stop_event.set()", ctx.stop_event.set)
    if ctx.worker_poller is not None:
        _guarded("worker_poller.stop()", ctx.worker_poller.stop)
    deadline = time.monotonic() + JOIN_SECONDS
    for poller in (ctx.poller, ctx.worker_poller):
        if poller is not None:
            _guarded("poller.join()", poller.join, timeout=max(0.0, deadline - time.monotonic()))
            _guarded("QObject.disconnect(poller)", QObject.disconnect, poller)  # static form only


def main() -> None:
    _configure_logging()
    logger.debug("Tray starting; pid=%d", os.getpid())
    launcher_watch.init()

    mac_accessory.before_qapplication()
    app = QApplication(sys.argv)
    outside_env.clean_this_process()  # #831: Qt has read its paths; the browser must not get them
    mac_accessory.after_qapplication(app.platformName())  # before any icon, menu or dialog (#368)
    # Brand Qt so taskbar/Alt+Tab read "Sethlans" (issue #106).
    app.setApplicationName("Sethlans")
    app.setApplicationDisplayName("Sethlans")
    app.setOrganizationName("Dryad and Naiad Software LLC")
    app.setQuitOnLastWindowClosed(False)

    ctx = _TrayContext()
    tray = QSystemTrayIcon()
    tray.setToolTip(_TOOLTIP)
    ctx.tray = tray
    lb_port = read_loopback_port(settings_path())
    ctx.poller = QtStatePoller(
        loopback_url=f"http://127.0.0.1:{lb_port}/api/status/public/",
        stop_event=ctx.stop_event,
        quit_requested_flag=ctx.quit_flag,
    )
    ctx.worker_poller = WorkerPoller()
    # The first menu already matches the launcher's state.
    app_phase.install(ctx, tray, read_phase(ctx.settings_dir))
    logger.info("Tray phase: %s", ctx.phase.state)
    _connect_poller(ctx, tray, app)

    timer = QTimer()
    timer.setInterval(STATE_POLL_MS)
    timer.timeout.connect(lambda: app_phase.tick(ctx, tray))
    # Start inside the event loop's first iteration (the poller's
    # cross-thread signals need the loop running).
    QTimer.singleShot(0, ctx.poller.start)
    QTimer.singleShot(0, ctx.worker_poller.start)
    QTimer.singleShot(0, timer.start)
    QTimer.singleShot(0, lambda: app_phase.first_notice(ctx))  # after tray.show()
    stop_timer = QTimer()
    stop_timer.timeout.connect(lambda: quit_if_stop_requested(app))
    stop_timer.start(STOP_POLL_MS)

    tray.show()
    try:
        app.exec()
    finally:
        _shutdown(ctx, timer, stop_timer)
