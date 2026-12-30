# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Decision state of the UE process runner's monitor loop (Unreal foundation
FR-UE-11): fatal log rules, the D3D12 adapter rule (card selection
FR-CU-3), the success marker and quit grace, log flood, per-tick conflicts,
cancel causes, shutdown, the wall timeout, hang and low main memory beside
another job (``memory_watch``, #803).

Each round of the loop (``process_runner``) asks in this order: the new log
lines (``lines``: a fatal line, a wrong card), the card by the memory reading
(``card_sample``), then ``decide``. The look into the system's log for a
silent render (``silence_watch``, #756) is the last thing ``decide`` does
before the memory watch and the quit grace, and a stop that comes during it wins.
"""
import threading
from typing import FrozenSet, List, Optional, Set

from sethlans_worker_agent.unreal_executor import silence_watch, system_table
from sethlans_worker_agent.unreal_executor.adapter_log import MISMATCH, AdapterWatch
from sethlans_worker_agent.unreal_executor.log_validation import LOG_FLOOD, LogScan, scan_line
from sethlans_worker_agent.unreal_executor.runner_monitor import CpuTracker, FloodTracker
from sethlans_worker_agent.unreal_executor.runner_types import (
    HANG_CPU_SECONDS, HANG_CPU_WINDOW_SECONDS, MAIN_MEMORY_LOW, WARMUP_STEP, RunSpec)


class MonitorState:
    """Per-launch decisions of the monitor loop (FR-UE-11 order: fatal, flood, conflict, cancel,
    shutdown, timeout, hang, low main memory, quit grace)."""

    def __init__(self, spec: RunSpec, started: float):
        self.spec = spec
        self.started = started
        self.deadline = started + spec.timeout_s
        self.last_growth = started
        self.marker_at: Optional[float] = None
        self.fatal_rule = ''
        self.detail = ''
        self.last_step = ''
        self.scan = LogScan()
        self.rules = tuple(spec.fatal_rules) + tuple(r for r in spec.count_rules if r not in spec.fatal_rules)
        self.cpu = CpuTracker(spec.excluded_images)
        self.flood = FloodTracker(spec.log_max_bytes, spec.log_flood_bytes_per_min)
        self.waiter = spec.shutdown_event or threading.Event()
        self.adapter = (AdapterWatch(spec.expected_adapter, spec.expected_ids) if spec.card_watch is None
                        else spec.card_watch.log)
        system = system_table.find()
        self.silence = silence_watch.for_launch(system.kernel_log if system is not None else (), spec.launch.env,
                                                spec.card_key, started, spec.hang_s,
                                                lambda: self._stop_cause() is not None, spec.first_output_dir)
        self.card_report = ''  # the driver's fault behind a 'hang'
        self.pids: Set[int] = set()  # every process the launch was seen with

    def lines(self, lines: List[str], now: float) -> Optional[str]:
        if any(map(silence_watch.is_progress, lines)):
            self.last_growth = now
        for text in lines:
            step = WARMUP_STEP.search(text)
            self.last_step = step.group(0)[:300] if step else self.last_step
            for rule in scan_line(text, self.scan, self.rules):
                if rule.severity == 'fatal' and not self.fatal_rule:
                    self.fatal_rule, self.detail = rule.name, text[:500]
            if self.adapter.line(text) and not self.fatal_rule:
                self.detail = text[:500]
            if (self.marker_at is None and self.spec.success_marker is not None
                    and self.spec.success_marker.search(text)):
                self.marker_at = now
        if self.fatal_rule:
            return 'fatal'
        return MISMATCH if self.adapter.mismatch else None

    def card_sample(self, reading, own_pids, *, running: bool, window: bool) -> Optional[str]:
        """One reading of the graphics memory: the reason to end a render that is on another card (UL-CARD-6)."""
        if not self.spec.card_watch.sample(reading, own_pids, running=running, window=window):
            return None
        self.detail = self.spec.card_watch.memory.problem
        return MISMATCH

    def _flood(self, now: float) -> Optional[str]:
        message = self.flood.check((self.spec.log_path, self.spec.stdout_path), now)
        if not message:
            return None
        self.scan.counts[LOG_FLOOD] = self.scan.counts.get(LOG_FLOOD, 0) + 1
        self.detail = message
        if self.marker_at is not None:
            return 'exited_after_grace'
        self.fatal_rule = LOG_FLOOD
        return 'fatal'

    def _stop_cause(self) -> Optional[str]:
        spec = self.spec
        cause = spec.cancel() if spec.cancel is not None else None
        if cause:
            return cause
        return 'shutdown' if spec.shutdown_event is not None and spec.shutdown_event.is_set() else None

    def _hang(self, now: float, pids: Optional[FrozenSet[int]]) -> bool:
        """Silent for ``hang_s`` and idle, or silent on a card that by the system's log stopped answering (#842: that
        is asked long before ``hang_s``)."""
        silent_s = now - self.last_growth
        cpu = self.cpu.cpu_over(HANG_CPU_WINDOW_SECONDS, now) if silent_s >= self.spec.hang_s else None
        idle = None if cpu is None else cpu < HANG_CPU_SECONDS
        if self.silence is not None and (self.marker_at is None or silent_s >= self.spec.hang_s):
            # Its work done, a silent Unreal is closing: that has its own limit (``quit_grace_s``).
            self.card_report = self.silence.check(now, self.last_growth, idle, pids or ())
        if not idle:
            if self.card_report:
                self.detail = (f"no log output or new picture for {int(now - self.silence.since)} s, and the system's log "
                               f"reports a graphics card fault ({self.card_report})")
            return bool(self.card_report)
        self.detail = (f"no log output for {int(silent_s)} s and {cpu:.1f} CPU-s "
                       f"in the last {int(HANG_CPU_WINDOW_SECONDS)} s")
        return True

    def _memory_low(self, now: float) -> bool:
        """#803: this job must give its main memory back. Not once its work is done: it ends by itself then."""
        if self.spec.memory_watch is None or self.marker_at is not None:
            return False
        message = self.spec.memory_watch.low(now)
        self.detail = message or self.detail
        return bool(message)

    def decide(self, now: float, pids: Optional[FrozenSet[int]] = None) -> Optional[str]:
        """The reason to end the launch, or ``None``; ``pids``: its live processes, ``None`` when not known."""
        spec = self.spec
        self.pids.update(pids or ())
        if self.marker_at is None and spec.success_check is not None and spec.success_check():
            self.marker_at = now
        reason = self._flood(now)
        if reason:
            return reason
        conflict = spec.tick_check() if spec.tick_check is not None else None
        if conflict:
            self.detail = conflict
            return 'local_conflict'
        cause = self._stop_cause()
        if cause:
            return cause
        if now >= self.deadline:
            return 'timeout'
        if self._hang(now, pids):
            return self._stop_cause() or 'hang'  # asked again: the look into the log takes time
        if self._memory_low(now):
            return MAIN_MEMORY_LOW
        if self.marker_at is not None and now - self.marker_at >= spec.quit_grace_s:
            return 'exited_after_grace'
        return None
