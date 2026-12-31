# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The Blender subprocess of one job: launch, watch, stop, and read its result
(split out of ``blender_executor``, Blender scenes SC-WK-4).

``run_process`` starts Blender in its own process group with the job's
work copy as ``cwd`` and environment (SC-WK-9), streams its output, and
polls every 2 s for the manager (cancel, or no longer ours) and the yield
event; a worker shutdown or the job's own stop ends the pause at once. ``collect_result`` turns
the outcome into the executor's 10-tuple, running the EXR/HDR thumbnail
pass inside the caller's scene scope.

Thread-safe dict of the last Blender stdout line per job id. Lock
ordering: ``_output_lock`` is below the WorkerCapacity lock, the
``_active_jobs_lock`` and the ``_recent_jobs_lock`` in job_processor.
"""
import logging
import os
import subprocess
import threading
from dataclasses import dataclass, field
from typing import Any, List

import psutil

from sethlans_worker_agent import blender_failure, blender_process, blender_stop, env_cleanup, job_output, scene_guard_script
from sethlans_worker_agent.blender_yield import handle_yield, terminate_process_tree, wait_for_next_poll
from sethlans_worker_agent.format_utils import EXR_HDR_FORMATS

logger = logging.getLogger(__name__)

_last_output_lines = {}
_output_lock = threading.Lock()


def get_last_output_line(job_id):
    """Return the last Blender stdout line for a given job, or None."""
    with _output_lock:
        return _last_output_lines.get(job_id)


def _stream_reader(stream, output_list, job_id=None):
    """Read a subprocess stream line by line into a list."""
    try:
        for line in iter(stream.readline, ''):
            output_list.append(line)
            if job_id is not None:
                with _output_lock:
                    _last_output_lines[job_id] = line.rstrip()
    finally:
        stream.close()


@dataclass
class RunOutcome:
    stdout_lines: List[str] = field(default_factory=list)
    stderr_lines: List[str] = field(default_factory=list)
    return_code: int = -1
    was_canceled: bool = False
    was_yielded: bool = False
    grace_outcome: str = "aborted"
    error_message: str = ""
    yield_monitor: Any = None


def _watch(process, job_id, job_data, render_engine, yield_event, outcome: RunOutcome,
           manual_stop_event, shutdown_event, expected_output=None) -> None:
    """Poll until Blender exits, the job is stopped or canceled, or it yields."""
    while process.poll() is None:
        if blender_stop.stop_on_shutdown(shutdown_event, process, job_id, job_data):  # #246, #247
            return
        try:  # manager check: canceled by the user, or no longer ours (#246)
            verdict = blender_stop.check_manager(job_id, process, job_data)
            if verdict is not None:
                outcome.was_canceled = verdict == blender_stop.CANCELED
                return
        except psutil.NoSuchProcess:
            if not psutil.pid_exists(process.pid):
                return
        if yield_event is not None and yield_event.is_set():  # FR-6
            outcome.was_yielded, outcome.grace_outcome = handle_yield(
                process, job_id, render_engine, outcome.yield_monitor, manual_stop_event, shutdown_event,
                expected_output)
            if (outcome.grace_outcome != "finished" and shutdown_event is not None and shutdown_event.is_set()
                    and not job_data.get(blender_stop.STOPPED_KEY)):
                job_data[blender_stop.STOPPED_KEY] = blender_stop.stop_reason(shutdown_event)  # #268: keep the reason
            return
        wait_for_next_poll(shutdown_event)


def _single_output(job_data, resolved_output_pattern):
    """The one file a single-frame job writes; None for a multi-frame job."""
    start, end = job_data.get('start_frame', 1), job_data.get('end_frame', 1)
    return job_output.frame_path(resolved_output_pattern, start) if start == end else None


def _stop_after_error(process, job_id, job_data) -> None:
    """An error after the start must not leave Blender running (#610); a stop that fails is logged."""
    if process is None:
        return
    try:
        if process.poll() is not None:
            return
    except OSError:  # unknown, so treat it as still running
        logger.exception("[Job %s] Could not check Blender (pid %s).", job_id, process.pid)
    try:
        terminate_process_tree(process.pid, job_id)
    except (OSError, psutil.Error):
        logger.exception("[Job %s] Could not stop Blender (pid %s).", job_id, process.pid)
    try:
        blender_stop.wait_for_exit(process, job_id, job_data, killed=True)  # still alive: its slot stays held
    except OSError:  # the wait itself failed: Blender may still live, so the slot stays held
        logger.exception("[Job %s] Could not wait for Blender (pid %s).", job_id, process.pid)
        reservation = job_data.get('_renderer_reservation')
        if reservation is not None:
            reservation.retain_until_restart()


def run_process(command, blend_path, job_data, *, yield_monitor_factory, manual_stop_event, shutdown_event,
                resolved_output_pattern, temp_script_path) -> RunOutcome:
    """Run Blender for the job and wait for it; the settings script is deleted afterwards."""
    job_id = job_data.get('id')
    outcome = RunOutcome()
    process = None
    try:
        popen_kwargs = {
            "stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
            "encoding": 'utf-8', "errors": 'surrogateescape',
            "cwd": os.path.dirname(blend_path),
            "env": env_cleanup.clean_env_for_blender(blend_path),
        }
        popen_kwargs.update(blender_stop.popen_group_kwargs())  # own process group/session (#247)
        logger.info(f"[Job {job_id}] Blender subprocess starting...")
        process = blender_process.popen(command, **popen_kwargs)  # ends with the worker (#610)
        logger.info(f"Blender subprocess launched with PID: {process.pid}")
        if yield_monitor_factory is not None:
            outcome.yield_monitor = yield_monitor_factory(process.pid)
        yield_event = outcome.yield_monitor.yield_event if outcome.yield_monitor else None
        readers = [threading.Thread(target=_stream_reader, args=(process.stdout, outcome.stdout_lines, job_id),
                                    daemon=True),
                   threading.Thread(target=_stream_reader, args=(process.stderr, outcome.stderr_lines), daemon=True)]
        for reader in readers:
            reader.start()
        _watch(process, job_id, job_data, job_data.get('render_engine', 'CYCLES'), yield_event, outcome,
               manual_stop_event, shutdown_event, _single_output(job_data, resolved_output_pattern))
        for reader in readers:
            reader.join(timeout=10)
        logger.info(f"[Job {job_id}] Blender subprocess finished.")
        outcome.return_code = blender_stop.wait_for_exit(
            process, job_id, job_data, killed=outcome.was_canceled or outcome.was_yielded)
        if not (outcome.was_canceled or outcome.was_yielded):
            blender_stop.mark_if_cut_short(shutdown_event, job_data, outcome.return_code, resolved_output_pattern)
        logger.info(f"Blender exit code: {outcome.return_code}")
    except Exception as e:
        outcome.error_message = f"Unexpected error during Blender execution: {e}"
        logger.critical(outcome.error_message, exc_info=True)
        outcome.return_code = -1
        _stop_after_error(process, job_id, job_data)
    finally:
        if outcome.yield_monitor is not None:  # must be in finally
            # A stopped render is not held up by the monitor's last look at the machine (#690); its reason is
            # read only after a yield.
            outcome.yield_monitor.stop(wait=not job_data.get(blender_stop.STOPPED_KEY))
        with _output_lock:
            _last_output_lines.pop(job_id, None)
        if temp_script_path and os.path.exists(temp_script_path):
            os.remove(temp_script_path)
            scene_guard_script.remove_register_script(temp_script_path)
    return outcome


def _log_output(job_id, outcome: RunOutcome) -> None:
    for lines, level, label in [(outcome.stdout_lines, logger.debug, "STDOUT"),
                                (outcome.stderr_lines, logger.warning, "STDERR")]:
        if lines:
            level(f"--- [Job {job_id}] Blender {label} ---")
            for line in lines:
                if line.strip():
                    level(f"[Job {job_id}] {line.strip()}")


def collect_result(outcome: RunOutcome, job_data, *, blender_path, blend_path, blender_format,
                   resolved_output_pattern, reservation, shutdown_event):
    """The executor's 10-tuple for a finished run; the thumbnail pass runs here (in the scene scope)."""
    job_id = job_data.get('id')
    start_frame, end_frame = job_data.get('start_frame', 1), job_data.get('end_frame', 1)
    stdout_output, stderr_output = "".join(outcome.stdout_lines), "".join(outcome.stderr_lines)
    error_message, success, final_output_path, thumbnail_path = outcome.error_message, False, None, None
    _log_output(job_id, outcome)
    single = job_output.frame_path(resolved_output_pattern, start_frame) if start_frame == end_frame else None
    if outcome.was_canceled:
        error_message = "Job was canceled by user request."
    elif job_data.get(blender_stop.STOPPED_KEY):  # never by exit code: may be 0 after a kill
        error_message = blender_stop.STOPPED_MESSAGE
    elif outcome.was_yielded and outcome.grace_outcome == "finished":
        logger.info("Render completed during yield grace period.")  # treated as success
        success, final_output_path = True, single
    elif outcome.was_yielded:
        error_message = "Job yielded to artist."
    elif outcome.return_code == 0:
        logger.info("Render command completed successfully.")
        success, final_output_path = True, single
    elif not error_message:
        error_message = blender_failure.describe_blender_failure(outcome.return_code, stderr_output, stdout_output)
        blender_failure.request_recheck_if_check_failed(outcome.return_code, stderr_output)  # #239
    if success and blender_format in EXR_HDR_FORMATS and start_frame == end_frame:
        from sethlans_worker_agent.blender_thumbnail import render_exr_hdr_thumbnail
        thumbnail_path = render_exr_hdr_thumbnail(job_data, blender_path, blend_path, start_frame,
                                                  resolved_output_pattern, reservation, stop_event=shutdown_event)
    logger.info(f"[Job {job_id}] Result: " + (
        'SUCCESS' if success else 'YIELDED' if outcome.was_yielded else
        'CANCELED' if outcome.was_canceled else 'FAILED'))
    return (success, outcome.was_canceled, outcome.was_yielded, stdout_output, stderr_output, error_message,
            final_output_path, thumbnail_path, outcome.yield_monitor, outcome.grace_outcome)
