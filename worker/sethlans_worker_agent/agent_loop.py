# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Main-loop helpers for the Sethlans Reborn Worker Agent.

Contains the polling-skip checks, registration helper, and per-iteration
work pump that drive ``agent.main``. Split out of ``agent.py`` to keep
that file under the 300-line cap.

Shared state (``_shutdown_event``, ``_active_threads``,
``_active_threads_lock``) and the ``_should_skip_polling`` callable are
resolved through the ``agent`` module namespace at call-time so test
patches that target ``sethlans_worker_agent.agent.*`` continue to work
without modification.
"""

import logging

from sethlans_worker_agent import (
    api_handler, blender_wait, config, hold, job_processor, keep_sending, manager_state, poll_wake, system_monitor,
    version_drain, version_sync,
)
from sethlans_worker_agent.benchmark import pump as benchmark_pump

logger = logging.getLogger(__name__)

_unreal_only_logged = False  # main loop thread only: the "Unreal jobs only" line was said (#776)


def _loop_wait(normal, is_busy):
    """The wait after this pass: ``normal``, cut while idle so the next pass comes when a manager wait's
    next ask is due (``blender_wait.loop_wait``). That pass's heartbeat is the call version sync
    needs; with no ask ahead, or while rendering, the wait is ``normal``."""
    return normal if is_busy else blender_wait.loop_wait(normal)


def _slot_total():
    """The number of capacity slots (0 before the capacity exists)."""
    capacity = job_processor.get_worker_capacity()
    return capacity.total if capacity is not None else 0


def _unreal_job_runs():
    """True while an Unreal job holds a graphics card."""
    capacity = job_processor.get_worker_capacity()
    return capacity is not None and capacity.has_unreal_job()


def _nothing_to_poll_for():
    """#776: True while no required Blender version is installed and no Unreal job can be taken either.

    Unreal needs no Blender, so a worker that can take an Unreal job still polls; that poll offers no
    Blender version, so it brings no Blender job (``job_processor._build_poll_params``). That is logged
    once until a Blender is ready or Unreal drops out; the skip is logged on every pass, quietly while an
    Unreal job renders.
    """
    global _unreal_only_logged
    if system_monitor.are_versions_ready():
        _unreal_only_logged = False
        return False
    if job_processor.asks_for_unreal():
        if not _unreal_only_logged:
            _unreal_only_logged = True
            logger.warning("No required Blender versions installed yet. Asking for Unreal jobs only until one is.")
        return False
    level = logging.DEBUG
    if not _unreal_job_runs():  # Unreal dropped out (its share, for example): say it again when it is back
        level, _unreal_only_logged = logging.WARNING, False
    logger.log(level, "No required Blender versions installed yet. Skipping job poll.")
    return True


def _should_skip_polling(hold_now):
    """Check if job polling should be skipped this cycle. Returns wait time or None.

    ``hold_now`` is the pass's hold verdict (``hold.verdict()``: paused, outside_hours, in_use or
    ``None``), the one the heartbeat of this pass carried, so the idle check runs once (WM-PA-2).
    """
    if hold_now == hold.PAUSED or job_processor.is_paused():  # fresh: a Pause confirmed after this pass's verdict
        logger.debug("Worker is paused. Skipping job poll.")
        return config.JOB_POLLING_INTERVAL_SECONDS
    if api_handler.is_auth_failed():
        logger.warning("Authentication failed. Skipping job poll. Heartbeats will continue.")
        return config.HEARTBEAT_INTERVAL_SECONDS
    if manager_state.blocks_polling():  # pending or disabled on the manager (WM-PA-4; logged once per change)
        logger.debug("The manager does not let this worker take jobs (%s). Skipping job poll.", manager_state.current())
        return config.HEARTBEAT_INTERVAL_SECONDS
    if _nothing_to_poll_for():
        return config.HEARTBEAT_INTERVAL_SECONDS
    if hold_now == hold.OUTSIDE_HOURS:  # schedule gate (FR-8)
        logger.debug("Outside claim window. Skipping job poll.")
        return config.JOB_POLLING_INTERVAL_SECONDS
    if hold_now == hold.IN_USE:  # idle gate (FR-1, FR-2)
        logger.debug("Machine is not idle. Skipping job poll.")
        return config.JOB_POLLING_INTERVAL_SECONDS
    return None


def _benchmark_holds_claims(agent):
    """BM-4, BM-5: start the next due benchmark; True while claims of both renderers must wait."""
    hold_claims, thread = benchmark_pump.step(agent._shutdown_event)
    if thread is not None:  # registered like a job thread, so a shutdown waits for it
        with agent._active_threads_lock:
            agent._active_threads.append(thread)
    return hold_claims


def _claims_must_wait(agent, is_busy):
    """True when this pass claims no job although nothing holds the worker as a whole."""
    if _benchmark_holds_claims(agent):  # a benchmark is due or runs: no claim until the last one is done (BM-5)
        logger.debug("A benchmark is due or running. Skipping poll.")
        return True
    # Capacity gate (FR-6). Source of truth is WorkerCapacity.is_full(),
    # NOT _active_jobs.
    if job_processor.capacity_is_full():
        logger.debug("Worker at capacity. Skipping poll.")
        return True
    if keep_sending.claims_must_wait():  # the manager takes no results: another render would only wait too (#897)
        logger.debug("Too many finished results wait for the manager. Skipping poll.")
        return True
    if is_busy and version_drain.holds_claims(agent._shutdown_event):  # last: only who would claim now (#777)
        logger.debug("Making room for a Blender install. Skipping poll.")
        return True
    return False


def _try_register_worker():
    """Attempt registration. Returns the worker ID on success, else None."""
    logger.warning("Worker not registered with Manager. Attempting registration...")
    if not config.API_TOKEN:
        manager_state.set_state(manager_state.NOT_ENROLLED)  # the token was dropped (WM-PA-5) or never saved
    new_id = system_monitor.register_with_manager(hold=hold.verdict())  # a worker that starts paused is held at once
    if not new_id:
        logger.error("Failed to register with manager. Retrying in 30 seconds...")
        return None
    job_processor.init_capacity()
    return new_id


def _run_loop_iteration(worker_id):
    """One iteration of the main loop after the worker is registered.

    Sends the heartbeat, processes pending downloads, runs the drift
    check, then either polls for and dispatches a job or skips
    polling (paused / auth fail / no Blender ready and no Unreal / capacity full / making room
    for an install).
    """
    # Resolve shared state through the agent module so test patches
    # targeting ``sethlans_worker_agent.agent.*`` are honoured.
    from sethlans_worker_agent import agent

    active_jobs = job_processor.get_active_jobs_snapshot()
    is_busy = len(active_jobs) > 0

    # The pass's hold is worked out once: the heartbeat reports it and the polling gate uses it (WM-PA-2).
    hold_now = hold.verdict()
    # Heartbeats run regardless of pause state.
    # A re-poll within the polling interval sends none (RP-6); the hold above is still worked out every pass.
    # A wait that ran out always heartbeats (version sync and the Blender ask run in it); a wake or a burst
    # re-poll inside the polling interval does not.
    if poll_wake.last_wait_timed_out() or poll_wake.heartbeat_due(config.JOB_POLLING_INTERVAL_SECONDS):
        system_monitor.send_heartbeat(is_busy=is_busy, hold=hold_now)
        poll_wake.note_heartbeat()

    if not is_busy and not agent._shutdown_event.is_set():
        version_sync.process_pending_downloads()

    # Pending slot rebuild, then the card check (FR-CL-4, FR-CK-1, #239): the
    # check fires once per heartbeat interval, and right away after a failed
    # GPU device check or an install (#777: after the installs, before a claim
    # takes a card again). A lost card stops only the jobs on it (FR-CL-5).
    job_processor.maybe_assert_gpu_list_unchanged()
    if agent._shutdown_event.is_set():  # a shutdown arrived meanwhile: claim nothing (#247)
        return

    if not is_busy:
        version_drain.finish()
        # A Blender installed in this pass reaches the manager before the poll can claim a job for it (#400).
        if system_monitor.report_new_installs(is_busy=is_busy, hold=hold_now):
            poll_wake.note_heartbeat()

    skip_wait = agent._should_skip_polling(hold_now)
    if skip_wait is not None:
        poll_wake.end_burst()
        poll_wake.wait(_loop_wait(skip_wait, is_busy), agent._shutdown_event)
        return

    if _claims_must_wait(agent, is_busy):
        poll_wake.end_burst()
        poll_wake.wait(_loop_wait(config.JOB_POLLING_INTERVAL_SECONDS, is_busy), agent._shutdown_event)
        return

    poll_wake.mark_poll_start()
    thread = job_processor.get_and_claim_job(worker_id)
    if thread is not None:
        with agent._active_threads_lock:
            agent._active_threads.append(thread)
        if poll_wake.burst_next(_slot_total()):  # claim burst: the next pass polls at once (RP-4)
            logger.debug("Job claimed. Polling again without waiting.")
            poll_wake.wait(0, agent._shutdown_event)
            return
    else:
        poll_wake.end_burst()

    wait = _loop_wait(config.JOB_POLLING_INTERVAL_SECONDS, is_busy)
    logger.debug(f"Loop finished. Sleeping for {wait} seconds.")
    poll_wake.wait(wait, agent._shutdown_event)
