# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What the manager says about this worker (worker management WM-PA-4).

The state comes from the heartbeat answer's ``approval`` and ``disabled``
fields, from the saved token being absent (``not_enrolled``) and from a 409 at
enrollment (``already_enrolled``). It is kept in memory for the worker page
and the polling gate: while ``pending`` or ``disabled`` the worker keeps
heartbeating but does not poll for jobs. Every change is logged once.

The state lock is a leaf: nothing else is taken while it is held and nothing is
logged under it.
"""
import logging
import threading

from sethlans_worker_agent import poll_wake  # a leaf module: imports nothing of the package

logger = logging.getLogger(__name__)

UNKNOWN = "unknown"
ACCEPTED = "accepted"
PENDING = "pending"
DISABLED = "disabled"
NOT_ENROLLED = "not_enrolled"
ALREADY_ENROLLED = "already_enrolled"

TEXTS = {
    PENDING: "Waiting for approval on the manager",
    DISABLED: "Turned off for Sethlans on the manager",
    NOT_ENROLLED: "Not enrolled",
    ALREADY_ENROLLED: ('This worker is already enrolled on the manager. Ask the admin to use "Make it join again" '
                       'or "Remove" in the "..." menu of the machine on the Machines page.'),
}
_NO_POLL = frozenset({PENDING, DISABLED})

_lock = threading.Lock()
_state = UNKNOWN


def current() -> str:
    """The current state, one of the module's constants."""
    with _lock:
        return _state


def blocks_polling() -> bool:
    """Whether the manager's view means no job poll (pending or disabled)."""
    return current() in _NO_POLL


def set_state(new: str) -> None:
    """Set the state; a change is logged once (WARNING for a state that stops work, INFO otherwise)."""
    global _state
    with _lock:
        before = _state
        changed = new != _state
        _state = new
    if not changed:
        return
    if new == ACCEPTED and before in _NO_POLL:  # an Accept or Enable: poll at once, lock released (RP-8)
        poll_wake.wake()
    if new in TEXTS:
        logger.warning("Worker: the manager's view of this worker: %s.", TEXTS[new].rstrip("."))
    else:
        logger.info("Worker: the manager's view of this worker: %s.", new)


def update_from_answer(answer) -> None:
    """Take the state from a heartbeat answer; an answer without ``approval`` changes nothing."""
    if not isinstance(answer, dict):
        return
    approval = answer.get("approval")
    if approval == "pending":
        set_state(PENDING)
    elif approval == "accepted":
        set_state(DISABLED if answer.get("disabled") is True else ACCEPTED)


def reset_for_tests() -> None:
    """Forget the state without logging."""
    global _state
    with _lock:
        _state = UNKNOWN
