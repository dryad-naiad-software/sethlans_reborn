# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One state per component while ``RUNNING`` (FR-CR-1, FR-CR-2, FR-CR-7a, FR-CR-9).

The components are ``manager``, ``front_door`` (the manager's Caddy) and
``worker``, as the mode has them. Each has exactly one state:

* ``ALIVE``: its process runs and answered;
* ``STARTING``: spawned, not yet up (``deadline``);
* ``STOPPING``: asked to stop, not yet gone (``kill_at``); ``then`` is the
  :class:`Target` it takes once the process is gone;
* ``PENDING``: a start is due at ``due``;
* ``PAUSED``: the restart limit was reached (it kept stopping, or never came up);
* ``STOPPED``: stopped by request (Quit Manager, a worker that exited 0);
* ``NOT_RESTARTABLE``: a restart cannot help (``reason`` says why).

This module holds states and times only. The processes stay in
``LoopContext.manager`` and ``LoopContext.worker`` (FR-CR-7a), so
``stop_all``, the unexpected-error path, Reset and Restart all keep seeing
them. Times come from the caller (the loop's injectable monotonic clock);
nothing here reads a clock, a process or a file, and nothing waits.

The loop thread is the only reader and writer.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from launcher import restart_policy as rp
from shared.topology import has_manager, has_worker

logger = logging.getLogger(__name__)

ALIVE = "ALIVE"
STARTING = "STARTING"
STOPPING = "STOPPING"
PENDING = "PENDING"
PAUSED = "PAUSED"
STOPPED = "STOPPED"
NOT_RESTARTABLE = "NOT_RESTARTABLE"

# The states that count as "working" for the machine state (FR-CR-7).
WORKING = frozenset({ALIVE, STARTING, STOPPING, PENDING})
# The states that hold a process (FR-CR-7a).
HOLDING = frozenset({ALIVE, STARTING, STOPPING})
# How long a stopped process may take before it is killed (FR-CR-3).
KILL_GRACE_SECONDS = {rp.MANAGER: 15.0, rp.WORKER: 30.0}
START_TIMEOUT_SECONDS = 180.0


@dataclass(frozen=True)
class Target:
    """A state to enter later (``Component.then``) or now (:meth:`Components.enter`)."""

    state: str
    due: float = 0.0
    reason: Optional[str] = None


@dataclass
class Component:
    name: str
    state: str = ALIVE
    deadline: float = 0.0
    kill_at: float = 0.0
    killed: bool = False
    warned_at: float = 0.0  # when a process that outlived kill() was last reported
    then: Optional[Target] = None
    due: float = 0.0
    reason: Optional[str] = None
    changed: int = 0  # the order of the last change that set a reason
    stop_times: List[float] = field(default_factory=list)
    up_at: Optional[float] = None  # when a start last came up; stops after it do not age out (#696)
    port_busy_since: Dict[int, float] = field(default_factory=dict)  # a start held back by a busy port (#610)


def target_for(decision: rp.Decision, now: float, why: str, component: str) -> Target:
    """The state a policy decision leads to; ``why`` is what stopped it (log reason)."""
    if decision.kind == rp.RESTART:
        seconds = f"{decision.delay:g}"
        return Target(PENDING, due=now + decision.delay, reason=f"{why}; restarting in {seconds} s")
    if decision.kind == rp.PAUSE:
        return Target(PAUSED, reason=rp.paused_reason(component))
    if decision.kind == rp.NOT_RESTARTABLE:
        return Target(NOT_RESTARTABLE, reason=why)
    return Target(STOPPED, reason=why)


class Components:
    """The components of the running mode and their states (module doc)."""

    def __init__(self) -> None:
        self._items: Dict[str, Component] = {}
        self._counter = 0
        self.written: Optional[str] = None  # the reason last given to the tray
        self.last_reason: Optional[str] = None  # the newest reason of any component (the FAILED reason)
        self.setup_reason: Optional[str] = None  # set when the manager exited 12

    # --- entering RUNNING ---------------------------------------------------------------

    def reset(self, mode: Optional[str], *, manager_up: bool, worker_up: bool, note: Optional[str] = None,
              worker_exit: Optional[int] = None, now: float = 0.0) -> None:
        """Forget everything and start from what ``mode`` runs (``enter_running``).

        The front door counts as running once Caddy started. A worker that did not start
        (``note`` says why, ``worker_exit`` is its exit code or ``None``) is classified like
        any other stop (``restart_policy``): an unattended node retries it after the back-off
        (up to the restart limit), a code that cannot be helped by a restart stays ``NOT_RESTARTABLE``."""
        self._items.clear()
        self._counter = 0
        self.setup_reason = self.last_reason = None
        for name in (rp.MANAGER, rp.FRONT_DOOR):
            if has_manager(mode):
                self._items[name] = Component(name)
        if has_manager(mode) and not manager_up:
            self.enter(rp.MANAGER, Target(NOT_RESTARTABLE, reason=note))
        if has_worker(mode):
            self._items[rp.WORKER] = Component(rp.WORKER)
            if not worker_up:
                decision = self.classify_stop(rp.WORKER, worker_exit, now)
                self.enter(rp.WORKER, target_for(decision, now, note or "The worker did not start", rp.WORKER))
        self.written = note  # what ``enter_running`` writes for the tray

    def get(self, name: str) -> Optional[Component]:
        return self._items.get(name)

    # --- changes (each one is a single place; the loop calls them) ------------------------

    def enter(self, name: str, target: Target) -> None:
        item = self._items[name]
        item.state, item.reason, item.due = target.state, target.reason, target.due
        item.then = None
        item.port_busy_since = {}
        if target.state == PAUSED:
            logger.warning("%s", target.reason)
        self._changed(item, target.reason)

    def _changed(self, item: Component, reason: Optional[str]) -> None:
        if reason is not None:
            self._counter += 1
            item.changed = self._counter
            self.last_reason = reason

    def note_reason(self, name: str, reason: str) -> bool:
        """Give a component a new reason without changing its state; False when it has it already."""
        item = self._items[name]
        if item.reason == reason:
            return False
        item.reason = reason
        self._changed(item, reason)
        return True

    def begin_start(self, name: str, now: float, timeout: float = START_TIMEOUT_SECONDS) -> None:
        """A process was spawned (its handle is already in the context)."""
        item = self._items[name]
        item.state, item.deadline, item.reason, item.then = STARTING, now + timeout, None, None

    def mark_alive(self, name: str, now: float) -> None:
        """The start came up; stops before ``now`` may age out of the restart limit (#696)."""
        item = self._items[name]
        item.state, item.reason, item.then, item.up_at = ALIVE, None, None, now

    def begin_stop(self, name: str, now: float, then: Target) -> None:
        """The process was asked to stop; it takes ``then`` once it is gone."""
        item = self._items[name]
        item.state, item.kill_at, item.killed, item.then = STOPPING, now + KILL_GRACE_SECONDS[name], False, then
        item.reason = then.reason
        self._changed(item, then.reason)

    def retarget(self, name: str, then: Target) -> None:
        """A stop is under way and the request changed (a tray Restart): new ``then``."""
        item = self._items[name]
        item.then = then
        item.reason = then.reason

    def finish_stop(self, name: str) -> None:
        item = self._items[name]
        self.enter(name, item.then or Target(STOPPED))

    def clear_history(self, name: str) -> None:
        """A tray Restart: the unexpected-stop list starts over (FR-CR-8)."""
        self._items[name].stop_times = []

    def record_stops(self, name: str, times: tuple) -> None:
        self._items[name].stop_times = list(times)

    def classify_stop(self, name: str, exit_code: Optional[int], now: float) -> rp.Decision:
        """The policy's decision for a component that stopped unasked; the stops that count are kept."""
        item = self._items[name]
        decision = rp.decide(name, exit_code, item.stop_times, now, item.up_at)
        self.record_stops(name, decision.stop_times)
        return decision

    # --- questions ----------------------------------------------------------------------

    def start_due(self, name: str, now: float) -> bool:
        item = self._items.get(name)
        return item is not None and item.state == PENDING and now >= item.due

    def working(self, name: str) -> bool:
        item = self._items.get(name)
        return item is not None and item.state in WORKING

    def manager_side_working(self) -> bool:
        """The manager and its front door count as one (FR-CR-7)."""
        return self.working(rp.MANAGER) and self.working(rp.FRONT_DOOR)

    def worker_remains(self) -> bool:
        """The worker is, or is on its way to being, running (Quit Manager's rule, FR-CR-8)."""
        item = self._items.get(rp.WORKER)
        if item is None:
            return False
        if item.state == STOPPING:
            return item.then is not None and item.then.state == PENDING
        return item.state in (ALIVE, STARTING, PENDING)

    def machine_working(self) -> bool:
        return self.manager_side_working() or self.working(rp.WORKER)

    def current_reason(self) -> Optional[str]:
        """The reason of the component whose state changed last, among those that have one."""
        held = [i for i in self._items.values()
                if i.reason is not None and i.state in (PENDING, PAUSED, NOT_RESTARTABLE, STOPPED)]
        return max(held, key=lambda i: i.changed).reason if held else None

    def take_note(self) -> Optional[tuple]:
        """``(reason,)`` when the reason differs from the one last written, else ``None``."""
        reason = self.current_reason()
        if reason == self.written:
            return None
        self.written = reason
        return (reason,)
