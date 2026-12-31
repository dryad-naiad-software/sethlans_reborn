# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Yield detection during active rendering (FR-4, FR-5).

The YieldMonitor watches for artist-return signals while the worker
has a Blender subprocess running. It checks fast-path triggers
(a program that began to use the card, an art program that was started,
session unlock) and the slow-path (sustained input activity for 90s).
Schedule window closure is also checked each poll.

Only what happens after the render began counts, and never the worker's
own programs (``started_programs``, #705).

The checks for a person run only where the claim gate would hold the worker
for one too, else a job handed back would be claimed again at once. So they
are skipped on a machine with no desktop, while a claim window that overrides
idle detection is in force, and while the last input is older than the gate's
limit or unknown: a program that starts by itself then stops nothing.

Each look uses the rules in effect at that moment, as one set (``render_rules``,
#886). With idle detection off it checks nothing. Where a saved change makes it
watch for a person who did not count until then, only what happens from then on
counts, as at the start of a render.

Thread safety contract:
- YieldMonitor writes ``_reason`` and ``_progress`` BEFORE calling
  ``_yield_event.set()``.
- ``Event.set()`` provides ordering via its internal Lock.
- The executor reads ``get_reason()`` only AFTER ``yield_event.is_set()``
  returns True, guaranteeing it sees the written values.
"""
import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Optional

from sethlans_worker_agent.idle_detection.input_monitor import (
    get_seconds_since_last_input,
)
from sethlans_worker_agent.idle_detection.schedule import (
    is_inside_claim_window,
    overrides_idle_detection,
)
from sethlans_worker_agent.idle_detection.session_win32 import (
    unlock_count,
)
from sethlans_worker_agent.idle_detection.started_programs import (
    StartedPrograms,
)
from sethlans_worker_agent.idle_detection.progress_parser import (
    parse_blender_progress,
)
from sethlans_worker_agent import blender_executor, render_rules

logger = logging.getLogger(__name__)

# Valid pattern for creative app names (FR-4b validation).
_APP_NAME_RE = re.compile(r"^[a-zA-Z0-9._-]+$")

# Yield poll interval in seconds.
_POLL_INTERVAL = 2

# Slow-path: gap that resets the presence timer.
_SLOW_PATH_GAP_SECONDS = 10


@dataclass
class YieldReason:
    """Describes why the worker yielded a render."""
    reason: str       # e.g. "artist_return_gpu_contention"
    progress: float   # 0.0-1.0 at trigger time


class YieldMonitor:
    """Monitors for artist-return signals while the worker is rendering.

    Instantiated when a render starts; stopped when the render ends or
    yield is triggered. Runs its monitoring loop on a daemon thread.
    """

    def __init__(
        self,
        blender_pid: int,
        job_id: int,
        render_engine: str,
        manual_stop_event: threading.Event,
        shutdown_event: threading.Event,
        watch_person: bool = True,
    ):
        self._blender_pid = blender_pid
        self._job_id = job_id
        self._render_engine = render_engine
        self._manual_stop_event = manual_stop_event
        self._shutdown_event = shutdown_event
        self._watch_person = watch_person  # False on a machine with no desktop

        self._yield_event = threading.Event()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._triggered = False
        self._reason: Optional[YieldReason] = None
        self._render_start_time = time.monotonic()
        self._unlocks_before = unlock_count()
        self._presence_start: Optional[float] = None  # slow path

        # The art programs and the time of input are the ones at the start of the render
        rules = render_rules.current()
        self._art_programs = _validated_creative_apps(rules.art_programs)
        self._started = StartedPrograms(self._art_programs)
        self._slow_path_threshold = rules.slow_path_seconds
        self._limit = _person_limit(rules)  # seconds without input, None: nobody is waited for
        self._watching = False  # whether the last look checked for a person

    @property
    def yield_event(self) -> threading.Event:
        """The event set when a yield trigger fires."""
        return self._yield_event

    def start(self) -> None:
        """Note what runs already, then start the monitoring daemon thread."""
        if self._watch_person and self._limit is not None:
            self._note_running_programs()
        self._thread = threading.Thread(
            target=self._monitor_loop,
            name=f"yield-monitor-{self._job_id}",
            daemon=True,
        )
        self._thread.start()

    def _note_running_programs(self) -> None:
        try:
            self._started.note_running()
        except Exception as exc:  # noqa: BLE001 - must not stop the render; the first look notes them
            logger.debug("Could not list the running programs: %s", exc)

    def stop(self, wait: bool = True) -> None:
        """Stop the monitor. MUST be called in the job thread's finally block.

        ``wait=False`` only tells its thread, a daemon, to end (issue #690).
        """
        self._stop_event.set()
        if wait and self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=5)

    def get_reason(self) -> Optional[YieldReason]:
        """Return the yield reason. Only valid after yield_event.is_set()."""
        return self._reason

    def _fire_trigger(self, reason_str: str) -> None:
        """Set the trigger with write-before-signal ordering."""
        progress = self._get_current_progress()
        self._reason = YieldReason(reason=reason_str, progress=progress)
        self._triggered = True
        self._yield_event.set()
        logger.info(
            "Yield triggered: %s (progress=%.2f) for job %s",
            reason_str, progress, self._job_id,
        )

    def _get_current_progress(self) -> float:
        """Get render progress from Blender stdout."""
        line = blender_executor.get_last_output_line(self._job_id)
        if not line:
            return 0.0
        progress = parse_blender_progress(line, self._render_engine)
        return progress if progress is not None else 0.0

    def _monitor_loop(self) -> None:
        """Polling loop: checks triggers every 2 seconds."""
        while not self._stop_event.is_set() and not self._shutdown_event.is_set():
            self._look()
            if self._triggered:
                break
            self._stop_event.wait(_POLL_INTERVAL)

    def _look(self) -> None:
        """One round of checks under the rules in effect now; the first that fires ends it."""
        rules = render_rules.current()
        if rules.idle_enabled:
            self._check_schedule_window(rules.window)
        if self._triggered or not self._watch_person:
            return
        self._follow(_person_limit(rules))
        self._watching = False
        if self._limit is None:
            self._presence_start = None
            return
        self._started.note_on_card()  # at the first look, also when nobody is here
        idle_secs = get_seconds_since_last_input()
        if idle_secs is None or idle_secs >= self._limit:  # the claim gate's own input rule
            self._presence_start = None
            return
        self._watching = True
        for check in (
            self._check_gpu_contention,
            self._check_creative_app_launch,
            self._check_session_unlock,
        ):
            check()
            if self._triggered:
                return
        self._check_slow_path(idle_secs)

    def _follow(self, limit: Optional[int]) -> None:
        """Take over the limit in effect now (#886).

        A saved change must not stop the render for something that did not count when it happened: where
        the last look did not check for a person and a higher limit makes this one do so, begin afresh.
        """
        before, self._limit = self._limit, limit
        if limit is None or self._watching or (before is not None and limit <= before):
            return
        self._started = StartedPrograms(self._art_programs)
        self._note_running_programs()
        self._unlocks_before = unlock_count()

    def _check_schedule_window(self, window_cfg) -> None:
        """Check if the schedule window just closed (FR-8g).

        Skips the check if less than 30 seconds have elapsed since
        render start to avoid killing jobs that were legitimately
        claimed at the boundary (e.g. 06:59:59 with window closing
        at 07:00:00).
        """
        elapsed = time.monotonic() - self._render_start_time
        if elapsed < 30:
            return
        if not is_inside_claim_window(window_cfg):
            self._fire_trigger("schedule_window_closed")

    def _check_gpu_contention(self) -> None:
        """Fast-path: a program started computing on the card (FR-4a)."""
        if self._started.card_program():
            self._fire_trigger("artist_return_gpu_contention")

    def _check_creative_app_launch(self) -> None:
        """Fast-path: creative application launched (FR-4b)."""
        try:
            name = self._started.art_program()
        except Exception as exc:
            logger.debug("Creative app check error: %s", exc)
            return
        if name is not None:
            logger.info("The program %s was started during job %s.", name, self._job_id)
            self._fire_trigger("artist_return_app_launch")

    def _check_session_unlock(self) -> None:
        """Fast-path: session unlocked since the render began (FR-4c)."""
        if unlock_count() != self._unlocks_before:
            self._fire_trigger("artist_return_session_unlock")

    def _check_slow_path(self, idle_secs: float) -> None:
        """Slow-path: sustained input activity (FR-5)."""
        if idle_secs >= _SLOW_PATH_GAP_SECONDS:
            self._presence_start = None  # a gap resets the timer
            return
        now = time.monotonic()
        if self._presence_start is None:
            self._presence_start = now
        if now - self._presence_start >= self._slow_path_threshold:
            self._fire_trigger("artist_return_sustained_activity")


def _person_limit(rules: render_rules.RenderRules) -> Optional[int]:
    """Seconds without input after which nobody is there; None where the claim gate waits for nobody."""
    if not rules.idle_enabled or overrides_idle_detection(rules.window):
        return None
    return rules.idle_seconds


def _validated_creative_apps(raw_list):
    """Validate and normalize creative app names (FR-4b)."""
    if not raw_list:
        return []
    validated = []
    for name in raw_list:
        name = str(name).strip()
        if not name:
            continue
        if not _APP_NAME_RE.match(name):
            logger.warning(
                "Rejecting creative_app_names entry %r: "
                "contains characters outside [a-zA-Z0-9._-].",
                name,
            )
            continue
        validated.append(name.lower())
    return validated
