# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The outcome of one :func:`launcher.login_start.apply` call (FR-AL-3, FR-AL-6)."""
from __future__ import annotations

from dataclasses import dataclass

APPLIED = "applied"      # the entry was written or rewritten
REMOVED = "removed"      # our entry was removed
UNCHANGED = "unchanged"  # nothing to do (already right, or already absent, or left alone)
SKIPPED = "skipped"      # not applicable here: no write, no removal
REFUSED = "refused"      # cannot work from here; any existing entry is left alone
FAILED = "failed"        # an error; the launcher logs a warning and goes on

FAILED_PREFIX = "Could not set start at login: "
NOTE_TURNED_OFF_WINDOWS = "turned off in Windows Startup apps"
NOTE_TURNED_OFF_USER = "turned off by the user"
NOTE_MOVE_TO_APPLICATIONS = "Move Sethlans to Applications to start it at login"


@dataclass(frozen=True)
class Result:
    """``status`` is one of the constants above; ``note`` is a short text for the tray ("" for none)."""

    status: str
    note: str = ""
    where: str = ""  # what was removed, for the remove-data report (set with :data:`REMOVED`)


def removed(where: str) -> "Result":
    """A :data:`REMOVED` result naming the entry."""
    return Result(REMOVED, where=where)


def failed(error: BaseException) -> Result:
    """A :data:`FAILED` result carrying the tray reason."""
    return Result(FAILED, f"{FAILED_PREFIX}{error}")
