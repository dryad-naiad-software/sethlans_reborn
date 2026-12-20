# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""The tray's phase: the launcher's state plus the finished setup mode.

The launcher's ``launcher_state.json`` says what state Sethlans is in
(:mod:`shared.tray.launcher_state`); the tray never works the state out
itself. ``setup_finished()`` (FR-SF-4) gives the mode, which decides
the ``RUNNING`` menu's sections, so a worker-only machine gets phases
too. The mode is kept only in ``RUNNING``: no other menu depends on it.

* :func:`read_phase`: both reads; never raises.
* :class:`Phase`: what the menu is built from. A change of any field
  rebuilds the menu.
* :func:`edge_notice`: the notification for a change of phase, if any:
  entering ``STARTING`` ("Sethlans is starting", in place of the old
  splash window), reaching ``RUNNING``, a new ``RUNNING`` reason
  (a child that ended), and ``FAILED``. The tray's first phase counts as
  a change from :data:`NO_PHASE`. A notice comes once per entry, never
  again while the state stays.

The Start at login item (FR-AL-6) is offered in ``RUNNING`` and ``FAILED`` only, the states where
the launcher reads the tray's markers (:func:`offers_login_item`).

Reset is offered only where the launcher acts on it, ``RUNNING`` and
``FAILED`` (security L5); Copy Setup Token only in ``SETUP``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from shared import settings_file
from shared.topology import has_manager, has_worker
from shared.tray import launcher_state as ls
from shared.tray.notifications import NotificationEvent

RESET_STATES = frozenset({ls.RUNNING, ls.FAILED})
NOTICE_TITLE = "Sethlans"
# FAILED comes from a start that failed or from an unexpected error while
# running, so its title names neither; the reason says which.
FAILED_TITLE = "Sethlans stopped on an error"
STARTING_MESSAGE = "Sethlans is starting."


@dataclass(frozen=True)
class Phase:
    """The launcher state and, in ``RUNNING`` only, the setup mode."""

    state: str
    port: Optional[int] = None
    reason: Optional[str] = None
    mode: Optional[str] = None
    start_at_login: Optional[bool] = None  # FR-AL-6: the launcher's word; None when it does not apply
    start_at_login_note: Optional[str] = None

    @property
    def manager(self) -> bool:
        """``RUNNING`` in a mode with the manager."""
        return self.state == ls.RUNNING and has_manager(self.mode)

    @property
    def worker(self) -> bool:
        """``RUNNING`` in a mode with the worker."""
        return self.state == ls.RUNNING and has_worker(self.mode)

    @property
    def offers_reset(self) -> bool:
        return self.state in RESET_STATES


def offers_login_item(phase: Phase) -> bool:
    """The Start at login item belongs to ``RUNNING`` and ``FAILED``."""
    return phase.state in RESET_STATES


NO_PHASE = Phase("")  # before the tray's first read: no state


def phase_from(state: ls.LauncherState, mode: Optional[str]) -> Phase:
    """The phase for a launcher state and a ``setup_finished()`` mode."""
    return Phase(state.state, state.port, state.reason, mode if state.state == ls.RUNNING else None,
                 state.start_at_login, state.start_at_login_note)


def read_phase(settings_dir: Optional[Path] = None) -> Phase:
    """Read the launcher state and the setup mode; never raises."""
    return phase_from(ls.read_launcher_state(settings_dir), settings_file.setup_finished())


def edge_notice(prev: Phase, nxt: Phase) -> Optional[NotificationEvent]:
    """The notification for the change ``prev`` -> ``nxt``, or ``None``."""
    if nxt.state == ls.FAILED and prev.state != ls.FAILED:
        return NotificationEvent(FAILED_TITLE, nxt.reason or "Open View Logs for details.")
    if nxt.state == ls.STARTING:
        return NotificationEvent(NOTICE_TITLE, STARTING_MESSAGE) if prev.state != ls.STARTING else None
    if nxt.state != ls.RUNNING:
        return None
    if prev.state != ls.RUNNING:
        message = "Sethlans is running." if nxt.reason is None else f"Sethlans is running. {nxt.reason}"
        return NotificationEvent(NOTICE_TITLE, message)
    if nxt.reason is not None and nxt.reason != prev.reason:
        return NotificationEvent(NOTICE_TITLE, nxt.reason)
    return None
