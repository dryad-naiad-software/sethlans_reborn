# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Waits whose limit can get shorter while they run (issue #690).

``not_after`` maps a wait's own deadline (``time.monotonic``) to the one
that holds now. The launcher's (``launcher.quit_state.not_after``) returns
an earlier one once Windows ends the session, so a wait that began before
that gives way too: it is asked again at every poll. Without ``not_after``
there is one plain wait of the whole time.
"""
from __future__ import annotations

import subprocess
import threading
import time
from typing import Callable, Optional

POLL_SECONDS = 0.25
NotAfter = Callable[[float], float]


def wait_polled(attempt: Callable[[float], bool], seconds: float, not_after: Optional[NotAfter] = None) -> bool:
    """``attempt(step)`` waits up to ``step`` seconds and says whether it is done; True once it is.

    It is tried at least once, also with no time left.
    """
    if not_after is None:
        return attempt(seconds)
    deadline = time.monotonic() + seconds
    while True:
        left = max(not_after(deadline) - time.monotonic(), 0.0)
        if attempt(min(POLL_SECONDS, left)):
            return True
        if left == 0.0:  # so the limit has really passed, whatever the clock's steps
            return False


def process_ended(proc: subprocess.Popen, seconds: float, not_after: Optional[NotAfter] = None,
                  after_poll: Optional[Callable[[], None]] = None) -> bool:
    """Whether ``proc`` ends within ``seconds``; ``after_poll`` runs after each poll that found it running."""
    def attempt(step: float) -> bool:
        try:
            proc.wait(timeout=step)
            return True
        except subprocess.TimeoutExpired:
            if after_poll is not None:
                after_poll()
            return False
    return wait_polled(attempt, seconds, not_after)


def thread_ended(thread: threading.Thread, seconds: float, not_after: Optional[NotAfter] = None) -> bool:
    """Whether ``thread`` ends within ``seconds``."""
    def attempt(step: float) -> bool:
        thread.join(timeout=step)
        return not thread.is_alive()
    return wait_polled(attempt, seconds, not_after)
