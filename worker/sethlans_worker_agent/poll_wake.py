# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Re-poll at once: the wake event of the main loop and the pacing state around it (RP-1 to RP-7).

A job thread that really frees a slot calls ``wake()``; the loop's wait then ends and the next pass
polls without waiting out the rest of the interval. Also held here, so ``agent_loop`` stays small:

* the floor between two poll starts (``MIN_POLL_GAP_SECONDS``), so a wake can never spin the loop;
* whether the last wait ran out (a normal or cut wait) rather than ending by a wake or a burst, which
  decides if the pass sends a heartbeat;
* the claim burst counter (RP-4);
* the time of the last heartbeat (RP-6), on an injectable monotonic clock.

No lost wake: ``wait`` clears the event just before it returns, i.e. before the pass reads capacity
and polls. A release after that sets the event again and the next wait returns at once.
"""

import threading
import time

MIN_POLL_GAP_SECONDS = 0.5
MAX_BURST_PASSES = 8

_event = threading.Event()
_lock = threading.Lock()
_clock = time.monotonic  # injectable (tests)
_last_poll_start = None
_last_timed_out = False
_last_heartbeat = None
_burst = 0


def wake():
    """End the loop's wait now (a slot was freed, or a shutdown was requested)."""
    _event.set()


def wait(timeout, stop):
    """Wait up to ``timeout`` seconds or until ``wake()``; returns True when woken.

    The floor then holds the pass back until ``MIN_POLL_GAP_SECONDS`` have passed since the previous
    poll started (``stop`` ends that hold early on a shutdown). The event is cleared last, so a wake
    that arrives at any point before the pass reads capacity is absorbed by that pass, never lost.
    """
    global _last_timed_out
    woken = _event.wait(max(0.0, timeout))
    with _lock:
        previous = _last_poll_start
        _last_timed_out = not woken and timeout > 0
    if previous is not None:
        remaining = MIN_POLL_GAP_SECONDS - (_clock() - previous)
        if remaining > 0:
            stop.wait(remaining)
    _event.clear()
    return woken


def mark_poll_start():
    """Record that a poll starts now; the floor counts from here."""
    global _last_poll_start
    with _lock:
        _last_poll_start = _clock()


def last_wait_timed_out():
    """True when the last wait ran out (a normal or cut wait); False for a wake, a burst or no wait yet."""
    with _lock:
        return _last_timed_out


def heartbeat_due(interval):
    """True when no heartbeat was sent in the last ``interval`` seconds (RP-6)."""
    with _lock:
        return _last_heartbeat is None or _clock() - _last_heartbeat >= interval


def note_heartbeat():
    """Record that a heartbeat was sent now (the pass's own, or ``report_new_installs``'s)."""
    global _last_heartbeat
    with _lock:
        _last_heartbeat = _clock()


def burst_next(total):
    """After a pass whose claim succeeded: True when the next pass starts with no wait (RP-4).

    At most ``total + 1`` passes in a row, never more than ``MAX_BURST_PASSES``; the pass after the
    last one gets False (the normal wait applies once) and the counter starts over.
    """
    global _burst
    with _lock:
        if _burst < min(max(total, 0) + 1, MAX_BURST_PASSES):
            _burst += 1
            return True
        _burst = 0
        return False


def end_burst():
    """A pass that claimed nothing (or skipped) ends the burst."""
    global _burst
    with _lock:
        _burst = 0


def reset_for_tests():
    """Forget all state."""
    global _last_poll_start, _last_timed_out, _last_heartbeat, _burst
    _event.clear()
    with _lock:
        _last_poll_start = None
        _last_timed_out = False
        _last_heartbeat = None
        _burst = 0
