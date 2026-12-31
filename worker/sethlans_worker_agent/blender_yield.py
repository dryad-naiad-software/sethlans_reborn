# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Blender subprocess yield and termination helpers (FR-6, FR-7).

Extracted from blender_executor.py to keep both modules under 300 lines.
Provides the SIGTERM->SIGKILL process tree kill, the abort-condition
checker, the pause between two polls, and the grace-period yield handler.
"""
import logging
import os
import time

import psutil

from sethlans_worker_agent import api_handler

logger = logging.getLogger(__name__)

POLL_SECONDS = 2  # between two looks at the manager while Blender runs


def wait_for_next_poll(stop_event, otherwise=None) -> None:
    """One poll pause, ended at once by ``stop_event`` (#690: a stop must not wait for the next look).

    Without a stop event the pause waits on the event ``otherwise``, or just sleeps.
    """
    event = stop_event if stop_event is not None else otherwise
    if event is None:
        time.sleep(POLL_SECONDS)
    else:
        event.wait(POLL_SECONDS)


def _safe_terminate(proc):
    """Terminate a single process; a vanished one is silent, a refused one is logged (#553)."""
    try:
        proc.terminate()
    except psutil.NoSuchProcess:
        pass
    except psutil.Error as exc:  # gone, or refused (AccessDenied): go on with the others (#553)
        logger.warning("Could not terminate process %s: %s", getattr(proc, 'pid', '?'), exc)


def _safe_kill(proc):
    """Kill a single process; a vanished one is silent, a refused one is logged (#553)."""
    try:
        proc.kill()
    except psutil.NoSuchProcess:
        pass
    except psutil.Error as exc:  # gone, or refused (AccessDenied): go on with the others (#553)
        logger.warning("Could not kill process %s: %s", getattr(proc, 'pid', '?'), exc)


def terminate_process_tree(pid, job_id=None):
    """SIGTERM -> 5s -> SIGKILL on the Blender process tree."""
    tag = f"[Job {job_id}] " if job_id else ""
    try:
        parent = psutil.Process(pid)
        children = parent.children(recursive=True)
        for child in children:
            _safe_terminate(child)
        _safe_terminate(parent)
        logger.info(f"{tag}Sent SIGTERM to process tree. Waiting up to 5s.")
        _, alive = psutil.wait_procs(children + [parent], timeout=5)
        if alive:
            logger.warning(
                f"{tag}{len(alive)} process(es) survived SIGTERM. "
                f"Escalating to SIGKILL."
            )
            for p in alive:
                _safe_kill(p)
        else:
            logger.info(f"{tag}All processes exited after SIGTERM.")
    except psutil.NoSuchProcess:
        logger.info(f"{tag}Process already exited.")
    except psutil.Error as exc:  # the tree could not be read (#553): the caller still waits for the process
        logger.error(f"{tag}Could not stop the process tree (pid {pid}): {exc}")


def should_abort(manual_stop_event, job_id, shutdown_event):
    """Return True if any abort condition is met (FR-6g).

    Checks:
    1. manual_stop_event.is_set() -- user triggered stop
    2. get_job_status(job_id) == 'CANCELED' -- manager canceled the job
    3. shutdown_event.is_set() -- worker is shutting down, or (when the
       executor passed ``blender_stop.JobStop``) the job's own card stop
       was requested (FR-CL-5)
    """
    if manual_stop_event is not None and manual_stop_event.is_set():
        return True
    if shutdown_event is not None and shutdown_event.is_set():
        return True
    if api_handler.get_job_status(job_id) == 'CANCELED':
        return True
    return False


def _grace_result(process, job_id, expected_output):
    """``"finished"`` only with exit code 0 and the expected output file (#268), else ``"aborted"``.

    ``expected_output`` is None for a multi-frame job (no single file to check).
    """
    code = process.poll()
    if code == 0 and (expected_output is None or os.path.isfile(expected_output)):
        return "finished"
    logger.warning("[Job %s] Blender exited during the yield grace time without a finished frame "
                   "(exit code %s); handing the job back.", job_id, code)
    return "aborted"


def handle_yield(process, job_id, render_engine, yield_monitor,
                 manual_stop_event, shutdown_event, expected_output=None):
    """Handle a yield event during rendering (FR-6).

    Determines whether to allow the current frame to finish (grace
    period) or abort immediately based on render engine and progress.

    Returns a tuple ``(was_yielded, grace_outcome)`` where:
    - ``was_yielded`` is always True (a yield was triggered).
    - ``grace_outcome`` is ``"finished"`` if the Blender process
      exited with code 0 and left ``expected_output`` during the grace
      period, ``"aborted"`` if it was killed, crashed, left no output or no
      grace was allowed (#268).
    """
    from sethlans_worker_agent.idle_detection.progress_parser import (
        parse_blender_progress,
    )
    from sethlans_worker_agent import render_rules
    from sethlans_worker_agent.blender_executor import get_last_output_line

    reason = yield_monitor.get_reason()
    line = get_last_output_line(job_id)
    progress = parse_blender_progress(line or "", render_engine)

    # Determine grace-period behavior (FR-6b, FR-6c)
    allow_finish = False
    if render_engine != 'CYCLES':
        # Eevee/Workbench: always allow to finish (fast renders)
        allow_finish = True
    elif progress is not None and progress >= 0.75:
        allow_finish = True

    reason_str = reason.reason if reason else "unknown"
    grace_outcome = "aborted"

    if allow_finish and process.poll() is None:
        grace_cap = render_rules.current().grace_cap_seconds
        deadline = time.monotonic() + grace_cap
        logger.info(
            "[Job %s] Yield (%s). Allowing finish (progress=%s, cap=%ds).",
            job_id, reason_str,
            f"{progress:.0%}" if progress else "indeterminate", grace_cap,
        )
        while process.poll() is None and time.monotonic() < deadline:
            if should_abort(manual_stop_event, job_id, shutdown_event):
                break
            wait_for_next_poll(shutdown_event, manual_stop_event)
        if process.poll() is None:
            p = progress or 0.0
            if p >= 0.95:
                logger.warning(
                    "Aborting job %s at %.0f%% after grace cap. "
                    "Frame may be in compositing/denoising.",
                    job_id, p * 100,
                )
            terminate_process_tree(process.pid, job_id)
        else:
            grace_outcome = _grace_result(process, job_id, expected_output)
    elif process.poll() is None:
        logger.info(
            "[Job %s] Yield (%s). Immediate abort (progress=%s).",
            job_id, reason_str,
            f"{progress:.0%}" if progress else "indeterminate",
        )
        terminate_process_tree(process.pid, job_id)
    else:
        grace_outcome = _grace_result(process, job_id, expected_output)

    return True, grace_outcome
