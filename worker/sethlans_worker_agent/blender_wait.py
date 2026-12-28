# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
When version sync tries a Blender install: back-off after failures and the wait for the manager.

Version sync runs on the agent's main loop, once per heartbeat. ``attempt``
is its one install step: it skips a version inside its back-off or its
manager wait, else calls ``blender_install.install`` without blocking and
records the outcome. It never sleeps.

**Back-off (BS-WK-9, unchanged from version sync).** A failed install (the
manager step and the online step both failed: one failure) waits
``min(60 * 2**attempts, 1800)`` s before the next try. A busy or stopped
install is not a failure (BS-WK-3).

**Manager wait (BS-WK-10: a sliding wait).**
While the manager answers ``queued`` or ``fetching``, the install returns
``WAITING`` with no online request. The wait table keeps, per version, the
time of the first such answer, the manager's last answer, the step and the
next ask; until the next ask the version is skipped. The delay to the next
ask (``next_delay``):

- the manager's hint (``retry_after``, already checked to 2-60 s by
  ``blender_from_manager``; clamped to 2-60 s again here) when it sent one;
- else the sliding step: 5, 10, 20, 40, then 60 s for every later ask
  (``ASK_STEPS``). Each unhinted ask with the same answer moves one step
  on (a hinted ask does not); an answer that differs from the last one
  (``queued`` -> ``fetching``) starts again at 5 s.

Once 30 min have passed since the first answer (a changed answer does not
move that time), the next attempt no longer waits: a ``queued``/``fetching``
answer then goes online at once. A ``ready`` answer, a successful install,
or the version leaving the download actions (``keep_waits``) clears the
entry. A wait is not a failure: no back-off.

Version sync runs only on a main-loop pass, inside the heartbeat, because
it acts on the heartbeat's answer (the required versions). So while the
worker is idle the loop's wait is ``loop_wait(normal)``: the normal wait
(the heartbeat interval while no Blender is installed and no Unreal job can
be taken, else the job polling interval), cut to the time until the
earliest next ask, but never below ``LOOP_WAIT_FLOOR`` (2 s). The pass that
wakes then sends the heartbeat version sync needs. With no next ask ahead the
wait is the normal one, so heartbeats come no more often than before. While
rendering, the loop keeps its normal wait (version sync then only queues
downloads). A busy worker with a free slot asks for the manager's answer alone,
at the same pace (``install_is_due``, #777).

Times come from ``_clock`` (``time.monotonic``; tests replace it). Each
table has its own leaf lock, never held while installing or logging.
"""
import logging
import threading
import time
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional

from shared.blender_sources import current_platform_id, is_version
from sethlans_worker_agent import blender_from_manager, blender_install
from sethlans_worker_agent.blender_from_manager import RETRY_AFTER_MAX, RETRY_AFTER_MIN, WAIT_STATES
from sethlans_worker_agent.capacity.recheck import request_gpu_list_recheck

logger = logging.getLogger(__name__)

_clock = time.monotonic  # injectable for tests

BACKOFF_BASE, BACKOFF_MAX = 60, 1800  # seconds
ASK_STEPS = (5, 10, 20, 40, 60)  # the sliding delays to the next ask; the last one repeats
MAX_WAIT_SECONDS = 30 * 60  # then go online
LOOP_WAIT_FLOOR = RETRY_AFTER_MIN  # the main loop never waits less for an ask than the shortest hint

_failed_lock = threading.Lock()  # leaf; guards _failed_versions
_failed_versions: Dict[str, Dict] = {}  # version -> {'attempts': n, 'next_retry': clock time}

_wait_lock = threading.Lock()  # leaf; guards _waits


@dataclass
class _Wait:
    first_answer: float  # clock time of the first queued/fetching answer
    next_ask: float
    state: Optional[str] = None  # the manager's last answer
    step: int = 0  # unhinted asks so far with that answer (the index into ASK_STEPS, capped at its last)


_waits: Dict[str, _Wait] = {}

_NOT_TRIED = (blender_install.InstallOutcome.BUSY, blender_install.InstallOutcome.STOPPED)


def next_delay(step: int, retry_after: Optional[int] = None) -> int:
    """Seconds to the next ask: the manager's hint clamped to 2-60 s, else ``ASK_STEPS[step]``."""
    if retry_after is not None:
        return min(max(retry_after, RETRY_AFTER_MIN), RETRY_AFTER_MAX)
    return ASK_STEPS[min(step, len(ASK_STEPS) - 1)]


def is_in_backoff(version: str) -> bool:
    with _failed_lock:
        info = _failed_versions.get(version)
        return bool(info and _clock() < info['next_retry'])


def record_failure(version: str) -> None:
    with _failed_lock:
        info = _failed_versions.get(version, {'attempts': 0})
        info['attempts'] += 1
        delay = min(BACKOFF_BASE * 2 ** info['attempts'], BACKOFF_MAX)
        info['next_retry'] = _clock() + delay
        _failed_versions[version] = info
        attempts = info['attempts']
    logger.warning(f"Blender {version} failed (attempt {attempts}). Retry in {delay}s.")


def clear_failure(version: str) -> None:
    with _failed_lock:
        _failed_versions.pop(version, None)


def is_waiting(version: str) -> bool:
    """True while ``version`` waits for the manager and its next ask has not come."""
    with _wait_lock:
        entry = _waits.get(version)
        return bool(entry and _clock() < entry.next_ask)


def waiting_versions() -> List[str]:
    """The versions that wait for the manager now (``is_waiting``), sorted; for the registration log (#329)."""
    now = _clock()
    with _wait_lock:
        return sorted(v for v, entry in _waits.items() if now < entry.next_ask)


def wait_expired(version: str) -> bool:
    """True when the manager has been fetching ``version`` for 30 min or more."""
    with _wait_lock:
        entry = _waits.get(version)
        return bool(entry and _clock() - entry.first_answer >= MAX_WAIT_SECONDS)


def seconds_to_next_ask() -> Optional[float]:
    """Seconds until the earliest next ask still to come, or None when no wait has one ahead.

    An entry whose next ask has passed is left out: its ask runs on the next
    loop pass anyway, and one kept by a back-off or a busy worker would
    otherwise pull the loop down to its floor for good.
    """
    now = _clock()
    with _wait_lock:
        ahead = [entry.next_ask for entry in _waits.values() if entry.next_ask > now]
    return min(ahead) - now if ahead else None


def loop_wait(normal: float) -> float:
    """The main loop's wait: ``normal``, or less so the next pass (heartbeat, then version sync) comes when
    the earliest next ask is due; never below ``LOOP_WAIT_FLOOR`` unless ``normal`` itself is."""
    due = seconds_to_next_ask()
    return normal if due is None else min(normal, max(LOOP_WAIT_FLOOR, due))


def record_wait(version: str, state: Optional[str] = None, retry_after: Optional[int] = None) -> int:
    """The manager answered ``state`` (``queued``/``fetching``): set the next ask (see the module text).

    Returns the delay in seconds.
    """
    now = _clock()
    with _wait_lock:
        entry = _waits.get(version)
        if entry is None:
            entry = _waits[version] = _Wait(first_answer=now, next_ask=now, state=state)
        elif entry.state != state:
            entry.state, entry.step = state, 0  # a changed answer starts the slide again
        delay = next_delay(entry.step, retry_after)
        entry.next_ask = now + delay
        if retry_after is None:
            entry.step = min(entry.step + 1, len(ASK_STEPS) - 1)
    return delay


def clear_wait(version: str) -> None:
    with _wait_lock:
        _waits.pop(version, None)


def keep_waits(versions: Iterable[str]) -> None:
    """Drop the wait of every version not in ``versions`` (the current download actions)."""
    keep = set(versions)
    with _wait_lock:
        for version in [v for v in _waits if v not in keep]:
            del _waits[version]


def reset() -> None:
    """Forget every failure and wait (tests)."""
    with _failed_lock:
        _failed_versions.clear()
    with _wait_lock:
        _waits.clear()


def skip_reason(version: str) -> Optional[str]:
    """Why version sync skips ``version`` this round, or None to try it."""
    if is_in_backoff(version):
        return "in backoff period"
    if is_waiting(version):
        return "waiting for the manager to fetch it"
    return None


def install_is_due(version: str) -> Optional[bool]:
    """True when an install tried now would not end in a wait for the manager (#777); installs nothing.

    Asks the manager when its next ask has come, and records a wait when it is still fetching the build or
    gives no usable answer (then None, not False). After 30 min of waiting the install goes online, so it is
    due without an ask.
    """
    platform_id = current_platform_id()
    if platform_id is None or not is_version(version) or skip_reason(version) is not None:
        return False
    if wait_expired(version):
        return True
    state, retry_after = blender_from_manager.ask_state(version, platform_id)
    if state is not None and state not in WAIT_STATES:
        return True
    record_wait(version, state, retry_after)
    return None if state is None else False


def _install(version: str):
    """Non-blocking install that ends on agent shutdown (BS-WK-3); waits for a fetching manager
    until 30 min have passed (BS-WK-10)."""
    from sethlans_worker_agent.agent_shutdown import _shutdown_event  # lazy: agent_shutdown loads the web UI
    return blender_install.install(version, blocking=False, stop=_shutdown_event,
                                   wait_for_manager=not wait_expired(version))


def attempt(version: str) -> Optional[bool]:
    """One version-sync install of ``version``: True installed, False failed, None not tried this round.

    None covers a skip (back-off, manager wait), a busy or stopped install
    and a new manager wait; none of them is a failure.
    """
    if skip_reason(version) is not None:
        return None
    result = _install(version)
    if result.outcome is blender_install.InstallOutcome.WAITING:
        delay = record_wait(version, result.manager_state, result.retry_after)
        logger.debug(f"Blender {version}: asking the manager again in {delay}s ({result.manager_state}).")
        return None
    if result.outcome in _NOT_TRIED:
        return None  # another install holds the version's lock, or shutdown: no back-off (BS-WK-3)
    if result.ok or result.manager_state == "ready":
        clear_wait(version)
    if result.ok:
        clear_failure(version)
        request_gpu_list_recheck()  # Blender may need it before it can use the cards: before the next claim (#777)
        return True
    record_failure(version)
    return False
