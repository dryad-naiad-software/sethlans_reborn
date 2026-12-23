# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The running loop's children, one pass at a time (FR-CR-3, FR-CR-4, FR-CR-5, FR-CR-7, FR-CR-7a).

:func:`step` is called once per pass of ``running.run`` and never waits:

* a child that ended on its own (still ``ALIVE`` or ``STARTING``) is
  classified by ``restart_policy.decide`` and its component takes the
  state the decision names (``PENDING``, ``PAUSED``, ``STOPPED``,
  ``NOT_RESTARTABLE``); a manager that ended also stops the broadcaster
  (its params deleted);
* a ``STARTING`` child is probed once (the manager on its Waitress public
  port over loopback, not through the front door; the worker on its page);
  up means ``ALIVE``, only once the child's own process tree holds the listener (#420, #610);
  at the deadline it is stopped and counts as an unexpected stop;
* a ``STOPPING`` child that is gone takes its next state; one that is
  still there is killed once ``kill_at`` passed;
* the front door (Caddy) runs only while the manager is ``ALIVE``, also after exit 12 (``front_door``);
* a ``PENDING`` start that is due spawns the process, unless a quit is
  pending (the quit target is read again just before the spawn) or no
  start may happen (the manager ended with 12, see below). A spawn error
  counts as an unexpected stop; a manager start stays pending, uncounted, while
  one of its ports is taken (``manager_ports``, #610);
* the manager ending with exit code 12 (no usable admin) stops the other
  children without waiting and returns ``SETUP`` only once no process is
  tracked, so a live worker is never overwritten by a later start;
* when nothing of the mode is working (FR-CR-7) every tracked process is
  stopped, and ``FAILED`` is returned once none is tracked.

The processes stay in ``ctx.manager`` and ``ctx.worker``, assigned right
after the spawn and before the first probe (FR-CR-7a); ``ctx.states``
holds states and times only. Any change of reason is written for the
tray once (a decision to leave ``RUNNING`` carries its own).
"""
from __future__ import annotations

import logging
from typing import Optional

from launcher import (caddy_wiring, cascade, child_stop, components, front_door, health_probe, manager_ports,
                      running_stopping, setup_state, supervision, waitress_ready)
from launcher import component_state as cs
from launcher import loop_decisions as ld
from launcher import restart_policy as rp
from launcher.loop_context import LoopContext, local_health_url, worker_health_port
from shared.manager_exit_codes import EXIT_NO_ADMIN

logger = logging.getLogger(__name__)

PROCESSES = (rp.MANAGER, rp.WORKER)
FAILED_FALLBACK = "Sethlans stopped"


def _proc(ctx: LoopContext, name: str):
    return getattr(ctx, name)


def _log_path(ctx: LoopContext, name: str):
    return ctx.manager_log if name == rp.MANAGER else ctx.worker_log


def health_url(name: str) -> str:
    """Where a ``STARTING`` child is probed (FR-CR-3)."""
    if name == rp.MANAGER:
        public = caddy_wiring.loopback_ports()[1]
        return f"http://127.0.0.1:{public}/api/health/"
    return local_health_url(worker_health_port())


def _quit_blocks(name: str) -> bool:
    target = supervision.quit_target()
    return target == supervision.QUIT_ALL or (target == supervision.QUIT_MANAGER and name == rp.MANAGER)


# --- stops ---------------------------------------------------------------------------


def _begin_stop(ctx: LoopContext, name: str, now: float, then: cs.Target) -> None:
    """Ask the process to stop and go on (FR-CR-3); ``then`` is its state once it is gone."""
    proc = _proc(ctx, name)
    if proc is None:
        ctx.states.enter(name, then)
        return
    if proc.poll() is None:
        try:
            child_stop.request_stop(proc)
        except OSError as exc:
            logger.warning("The stop request to the %s failed: %s", name, exc)
    ctx.states.begin_stop(name, now, then)


def _unexpected_target(ctx: LoopContext, name: str, now: float, why: str) -> cs.Target:
    """Record an unexpected stop (no exit code) and the state it leads to."""
    decision = rp.decide(name, None, ctx.states.get(name).stop_times, now)
    ctx.states.record_stops(name, decision.stop_times)
    return cs.target_for(decision, now, why, name)


def _ended(ctx: LoopContext, name: str, code: Optional[int], now: float) -> None:
    """A child still tracked as running ended on its own (FR-CR-4)."""
    setattr(ctx, name, None)
    if name == rp.MANAGER:
        supervision.stop_broadcaster(ctx.params_dir)
    program = rp.LABELS[name]
    why = components.failure_reason(_log_path(ctx, name), code, program)
    decision = rp.decide(name, code, ctx.states.get(name).stop_times, now)
    ctx.states.record_stops(name, decision.stop_times)
    logger.warning("The %s ended (exit code %s): %s", name, code, why)
    if decision.kind == rp.NO_ADMIN:
        ctx.states.setup_reason = why
    ctx.states.enter(name, cs.target_for(decision, now, why, name))


# --- one component ---------------------------------------------------------------------


def _listening(ctx: LoopContext, name: str) -> bool:
    """One non-blocking check that the child's own listener is there: the manager's on its public
    port (issue #420), the worker's on any loopback port, so another program's page cannot answer
    for it (#610)."""
    proc = _proc(ctx, name)
    port = caddy_wiring.loopback_ports()[1] if name == rp.MANAGER else None
    return proc is not None and waitress_ready.listener_is_ours(proc.pid, port)


def _bad_worker_port(ctx: LoopContext, name: str, now: float, exc: ValueError) -> None:
    """A worker port setting that is not a port number is the worker's failure only (#550); the
    manager keeps running. The reason names the setting and its value."""
    why = f"The worker could not start: {exc}"
    logger.warning("%s", why)
    proc = _proc(ctx, name)
    target = _unexpected_target(ctx, name, now, why)
    if proc is None:
        ctx.states.enter(name, target)
    else:
        _begin_stop(ctx, name, now, target)


def _probe(ctx: LoopContext, name: str, now: float) -> None:
    try:
        url = health_url(name)
    except ValueError as exc:  # the worker page's port setting (#550); the manager's path is unchanged
        if name != rp.WORKER:
            raise
        _bad_worker_port(ctx, name, now, exc)
        return
    if _listening(ctx, name) and health_probe.probe_health_once(url):
        ctx.states.mark_alive(name)
        logger.info("The %s is up", name)
    elif now >= ctx.states.get(name).deadline:
        why = f"{rp.LABELS[name]} did not answer within {cs.START_TIMEOUT_SECONDS:.0f} s"
        logger.warning("%s; stopping it", why)
        _begin_stop(ctx, name, now, _unexpected_target(ctx, name, now, why))


def _reap_one(ctx: LoopContext, name: str, now: float) -> bool:
    """Handle a child tracked as running that has ended; True when it had."""
    comp, proc = ctx.states.get(name), _proc(ctx, name)
    if comp.state not in (cs.ALIVE, cs.STARTING) or (proc is not None and proc.poll() is None):
        return False
    _ended(ctx, name, None if proc is None else proc.returncode, now)
    return True


def reap(ctx: LoopContext) -> None:
    """Handle the children that ended since the last pass, so a decision made before the rest of the
    pass (Quit Manager) sees their new states."""
    now = ctx.clock()
    for name in PROCESSES:
        if ctx.states.get(name) is not None:
            _reap_one(ctx, name, now)


def _service(ctx: LoopContext, name: str, now: float) -> None:
    comp = ctx.states.get(name)
    if comp.state in (cs.ALIVE, cs.STARTING):
        if not _reap_one(ctx, name, now) and comp.state == cs.STARTING:
            _probe(ctx, name, now)
    elif comp.state == cs.STOPPING:
        running_stopping.stopping(ctx, name, _proc(ctx, name), now)


def _spawn(ctx: LoopContext, name: str, now: float) -> None:
    """Start the process of a due ``PENDING`` component; no process may be tracked."""
    if _proc(ctx, name) is not None or _quit_blocks(name):  # the quit target, read just before the spawn
        return
    try:
        if name == rp.MANAGER:
            if manager_ports.holds_back(ctx.states, now):  # a taken port: no manager, no wait (#610)
                return
            supervision.stop_broadcaster(ctx.params_dir)  # the new manager writes its params again
            ctx.manager = components.start_manager(ctx.manager_log)
        else:
            try:
                worker_health_port()  # a bad port setting is the worker's failure, not a spawn (#550)
            except ValueError as exc:
                _bad_worker_port(ctx, name, now, exc)
                return
            ctx.worker = components.start_worker(ctx.worker_log)
    except Exception:  # noqa: BLE001 - a spawn error is an unexpected stop (FR-CR-3)
        logger.exception("Could not start the %s", name)
        why = f"{rp.LABELS[name]} could not start; see launcher.log"
        ctx.states.enter(name, _unexpected_target(ctx, name, now, why))
        return
    ctx.states.begin_start(name, now)
    logger.info("The %s started again (pid %s)", name, _proc(ctx, name).pid)


# --- tray Restart ---------------------------------------------------------------------------


def restart(ctx: LoopContext, name: str, now: float) -> None:
    """Tray Restart of one component (FR-CR-8): cancel what waits, clear the stop list, stop a
    live process without waiting and start a fresh one once it is gone."""
    comp = ctx.states.get(name)
    if comp is None:
        logger.info("Restart of the %s asked; this mode has none", name)
        return
    ctx.states.clear_history(name)
    fresh = cs.Target(cs.PENDING, due=now)
    if comp.state == cs.STOPPING:
        ctx.states.retarget(name, fresh)
    elif comp.state in (cs.ALIVE, cs.STARTING):
        _begin_stop(ctx, name, now, fresh)
    else:
        ctx.states.enter(name, fresh)


# --- the machine ------------------------------------------------------------------------------


def _tracked(ctx: LoopContext) -> bool:
    return ctx.manager is not None or ctx.worker is not None


def stop_component(ctx: LoopContext, name: str, now: float, then: cs.Target) -> None:
    """Stop one component without waiting, to end in ``then``: a live process is asked to stop
    (one already stopping only changes its target, so nothing starts again meanwhile), a start
    that waits is cancelled. Other states stay as they are."""
    comp = ctx.states.get(name)
    if comp is None:
        return
    if _proc(ctx, name) is not None and comp.state in cs.HOLDING:
        if comp.state == cs.STOPPING:
            ctx.states.retarget(name, then)
        else:
            _begin_stop(ctx, name, now, then)
    elif comp.state == cs.PENDING:
        ctx.states.enter(name, then)


def _stop_all_tracked(ctx: LoopContext, now: float) -> None:
    for name in PROCESSES:
        stop_component(ctx, name, now, cs.Target(cs.STOPPED))


def restart_all(ctx: LoopContext, mode: str) -> ld.Decision:
    """Restart of everything (tray Restart all, Restart in FAILED): the worker, then the manager
    stop, and ``STARTING`` begins again in ``mode``."""
    cascade.cascade_quit(ctx.worker, ctx.manager, None, second_quit_check=ctx.second_quit_check)
    ctx.worker = ctx.manager = None
    return ld.Decision(ld.STARTING, mode=mode)


def _after_manager_exit_12(ctx: LoopContext, now: float) -> Optional[ld.Decision]:
    """Stop the others without waiting; ``SETUP`` once nothing is tracked (FR-CR-4)."""
    _stop_all_tracked(ctx, now)
    if _tracked(ctx):
        return None
    return ld.decide_after_manager_exit(EXIT_NO_ADMIN, setup_kind=None, reason=ctx.states.setup_reason)


def step(ctx: LoopContext) -> Optional[ld.Decision]:
    """One pass over the children (module doc); a decision when the loop must leave ``RUNNING``."""
    now = ctx.clock()
    states = ctx.states
    for name in PROCESSES:
        if states.get(name) is not None:
            _service(ctx, name, now)
    decision = None
    if states.setup_reason is not None:
        front_door.step(ctx, now)  # the manager is gone: no Caddy while the worker finishes stopping (#420)
        decision = _after_manager_exit_12(ctx, now)
    else:
        front_door.step(ctx, now)
        for name in PROCESSES:
            if states.start_due(name, now):
                _spawn(ctx, name, now)
        if not states.machine_working():
            _stop_all_tracked(ctx, now)
            if not _tracked(ctx):
                decision = ld.Decision(ld.FAILED, reason=states.last_reason or FAILED_FALLBACK)
    note = states.take_note()
    if decision is None and note is not None:  # a decision carries its own reason
        setup_state.write_launcher_state(ld.RUNNING, port=ctx.port, reason=note[0])
    return decision
