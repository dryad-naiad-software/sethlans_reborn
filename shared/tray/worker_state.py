# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""What the tray says about this computer's worker (issue #708).

:func:`state_from` turns an answer of the worker's ``GET /api/status`` into
one of the states below; :data:`TEXTS` holds the only words the tray shows
for them. Nothing from the answer itself is ever displayed. Only keys that
the page gives to everybody are read (``rendering``, the number of running
jobs, and ``worker``), so the tray needs no page password. No Qt here.
"""

from __future__ import annotations

from typing import Any

STARTING = "starting"  # no answer yet, or the worker is being started again
IDLE = "idle"
RENDERING = "rendering"
RENDERING_PAUSED = "rendering_paused"
PAUSED = "paused"
NOT_ENROLLED = "not_enrolled"
ALREADY_ENROLLED = "already_enrolled"
PENDING = "pending"
DISABLED = "disabled"
NOT_ANSWERING = "not_answering"

TEXTS = {
    STARTING: "Starting...",
    IDLE: "Ready",
    RENDERING: "Rendering",
    # A pause lets every running job finish and takes no new one (worker_pause).
    RENDERING_PAUSED: "Rendering (paused, takes no new jobs)",
    PAUSED: "Paused",
    NOT_ENROLLED: "Not enrolled",
    ALREADY_ENROLLED: "Already enrolled on the manager",
    PENDING: "Waiting for approval",
    DISABLED: "Turned off for Sethlans on the manager",
    NOT_ANSWERING: "Not answering",
}
RENDERING_STATES = frozenset({RENDERING, RENDERING_PAUSED})
# The worker's ``manager_state`` values that keep it from working; "unknown" and "accepted" do not.
_MANAGER_STATES = {
    "not_enrolled": NOT_ENROLLED,
    "already_enrolled": ALREADY_ENROLLED,
    "pending": PENDING,
    "disabled": DISABLED,
}


class WrongAnswer(Exception):
    """Something answered, but not as the worker does."""


def state_from(answer: Any) -> str:
    """The worker's state, first match wins: a running job, the manager's word, the pause, idle."""
    worker = answer.get("worker") if isinstance(answer, dict) else None
    if not isinstance(worker, dict):
        raise WrongAnswer("no worker object")
    jobs, paused, manager = answer.get("rendering"), worker.get("paused"), worker.get("manager_state")
    if not (type(jobs) is int and isinstance(paused, bool) and isinstance(manager, str)):
        raise WrongAnswer("a key is missing or of the wrong type")
    if jobs:
        return RENDERING_PAUSED if paused else RENDERING
    return _MANAGER_STATES.get(manager) or (PAUSED if paused else IDLE)
