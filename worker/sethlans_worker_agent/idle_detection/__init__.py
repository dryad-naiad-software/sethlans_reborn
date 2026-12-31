# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Idle detection package -- public API.

Provides ``is_idle()`` for the main loop's claim gate and
``get_worker_runtime_state()`` for status reporting. Includes a
cooldown mechanism: when a yield trigger fires, ``is_idle()`` returns
False for at least one full idle polling interval (10 seconds) to
prevent the race where the worker immediately re-claims after yield.

The worker's own renders and benchmarks never make the machine "not idle":
while one runs, the card and processor load says nothing about a person, so
only the input check counts (#705).

Initializes the appropriate platform backend at first call.
"""
import logging
import threading
import time
from typing import Optional, Tuple

from sethlans_worker_agent import own_load, render_rules
from sethlans_worker_agent.idle_detection.headless import is_headless
from sethlans_worker_agent.idle_detection.input_monitor import (
    get_seconds_since_last_input,
)
from sethlans_worker_agent.idle_detection.contention import (
    check_gpu_contention,
    check_cpu_contention,
    forget_cpu_samples,
)
from sethlans_worker_agent.idle_detection.schedule import (  # noqa: F401
    is_inside_claim_window,
)
from sethlans_worker_agent.idle_detection.yield_monitor import (  # noqa: F401
    YieldMonitor,
    YieldReason,
)
from sethlans_worker_agent.idle_detection.session_win32 import (  # noqa: F401
    start_session_monitor,
)

logger = logging.getLogger(__name__)

# Idle detection polling interval (not configurable in v1).
IDLE_POLL_INTERVAL_SECONDS = 10

# Cooldown: after a yield trigger, force "not idle" for at least one
# full polling interval to prevent immediate re-claim (FR-11).
_cooldown_lock = threading.Lock()
_cooldown_until: float = 0.0

# Cached headless detection result (evaluated once at first call).
_headless_result: Optional[bool] = None
_headless_lock = threading.Lock()

# When ``input_time_known`` last looked, and what it found.
_INPUT_KNOWN_SECONDS = 30
_input_known: Optional[Tuple[float, bool]] = None
_input_known_lock = threading.Lock()

# Track idle gate state for transition logging (FR-11c).
_last_idle_result: Optional[bool] = None


def set_yield_cooldown() -> None:
    """Called when a yield trigger fires.

    Forces ``is_idle()`` to return False for at least one full idle
    polling interval, preventing the race where the worker re-claims
    immediately after yielding.
    """
    with _cooldown_lock:
        global _cooldown_until
        _cooldown_until = time.monotonic() + IDLE_POLL_INTERVAL_SECONDS


def _is_in_cooldown() -> bool:
    """Return True if we are within the post-yield cooldown window."""
    with _cooldown_lock:
        return time.monotonic() < _cooldown_until


def machine_is_headless() -> bool:
    """Whether this machine has no desktop (evaluated at the first call)."""
    global _headless_result
    with _headless_lock:
        if _headless_result is None:
            _headless_result = is_headless()
        return _headless_result


def is_idle(rules: Optional[render_rules.RenderRules] = None) -> bool:
    """Return True if the machine is idle and no contention is detected.

    Checks (all must pass):
    1. Not in post-yield cooldown
    2. Idle detection is enabled (not headless, not disabled by config)
    3. Input idle time exceeds threshold
    4. No GPU contention (skipped while the worker's own renders load the machine)
    5. No CPU contention (likewise)

    Returns True immediately on headless hosts or when idle detection
    is explicitly disabled. ``rules`` is the set the caller already used
    for the hours; without it the one in effect now.
    """
    global _last_idle_result

    if rules is None:
        rules = render_rules.current()

    # Headless hosts: always idle (FR-3b)
    if machine_is_headless():
        return True

    # Config disabled: always idle (FR-3d)
    if not rules.idle_enabled:
        return True

    # Post-yield cooldown: NOT idle
    if _is_in_cooldown():
        _log_transition(False, "post-yield cooldown active")
        return False

    # Input idle check
    idle_seconds = get_seconds_since_last_input()
    if idle_seconds is None:
        # API unavailable: graceful degradation to schedule-only mode
        logger.debug("Input idle detection unavailable, treating as idle.")
        return True

    threshold = rules.idle_seconds
    if idle_seconds < threshold:
        _log_transition(False, f"input {idle_seconds:.0f}s < threshold {threshold}s")
        return False

    if own_load.is_present():
        forget_cpu_samples()  # or the render's load would count against the machine once it ends
        _log_transition(True, "no input; the load is the worker's own")
        return True

    # GPU contention check
    if check_gpu_contention(rules.gpu_limit):
        _log_transition(False, "GPU contention detected")
        return False

    # CPU contention check
    if check_cpu_contention(rules.cpu_limit):
        _log_transition(False, "CPU contention detected")
        return False

    _log_transition(True, "machine idle")
    return True


def input_time_known() -> bool:
    """Whether the system tells when the keyboard or mouse was last used; looked up at most twice a minute.

    For the worker page, which anybody on the network may ask: on some systems each look starts a program.
    """
    global _input_known
    now = time.monotonic()
    with _input_known_lock:
        if _input_known is None or now - _input_known[0] >= _INPUT_KNOWN_SECONDS:
            _input_known = (now, get_seconds_since_last_input() is not None)
        return _input_known[1]


def _log_transition(current: bool, reason: str) -> None:
    """Log idle gate state transitions at INFO, steady state at DEBUG."""
    global _last_idle_result
    if _last_idle_result is not None and _last_idle_result != current:
        logger.info("Idle gate: %s (%s)", "passing" if current else "blocking", reason)
    else:
        logger.debug("Idle gate: %s (%s)", "passing" if current else "blocking", reason)
    _last_idle_result = current


def get_worker_runtime_state() -> str:
    """Return a human-readable runtime state for status reporting.

    Returns one of: 'idle_available', 'idle_waiting', 'headless',
    'disabled', 'contention', 'active'.
    """
    rules = render_rules.current()

    if machine_is_headless():
        return "headless"
    if not rules.idle_enabled:
        return "disabled"
    if _is_in_cooldown():
        return "idle_waiting"

    idle_seconds = get_seconds_since_last_input()
    if idle_seconds is None:
        return "disabled"

    if idle_seconds < rules.idle_seconds:
        return "active"

    if own_load.is_present():
        return "idle_available"
    if check_gpu_contention(rules.gpu_limit):
        return "contention"
    if check_cpu_contention(rules.cpu_limit):
        return "contention"

    return "idle_available"
