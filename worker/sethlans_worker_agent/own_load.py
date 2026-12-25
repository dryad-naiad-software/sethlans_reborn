# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Whether the worker's own renders and benchmarks load this computer (#705).

``is_present()`` is true from the start of one until ``SETTLE_SECONDS``
after the last one ended: ``nvidia-smi`` and the processor figure still
cover the render for a moment. The idle check then does not take the load
for a person's. While own renders follow each other without a pause, a long
task that a person left running is therefore not seen.
"""
import threading
import time
from contextlib import contextmanager
from typing import Optional

SETTLE_SECONDS = 10

_lock = threading.Lock()  # leaf lock: guards both values below
_running = 0
_last_end: Optional[float] = None


@contextmanager
def rendering():
    """Around one job or benchmark, on its own thread (also usable as a decorator)."""
    global _running, _last_end
    with _lock:
        _running += 1
    try:
        yield
    finally:
        with _lock:
            _running -= 1
            _last_end = time.monotonic()


def is_present() -> bool:
    with _lock:
        return _running > 0 or (_last_end is not None and time.monotonic() - _last_end < SETTLE_SECONDS)


def reset_for_tests() -> None:
    global _running, _last_end
    with _lock:
        _running, _last_end = 0, None
