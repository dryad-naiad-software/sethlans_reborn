# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Reporting one render result to the manager (split out of job_lifecycle).

Upload, status report, yield outcome and the local recent-jobs list. A
result the worker stopped (#246, #247) is not reported: it is handed back
with yield-requeue on a worker shutdown, or left alone when the job is no
longer ours. A 409 on the upload or on the status report means the job is
no longer assigned to this worker (#217): nothing more is sent and the
local output is removed; a user-cancelled job whose CANCELED report gets
that 409 (it is already terminal) is still recorded as cancelled.

A job is reported DONE only when its output was uploaded (#249). A missing
output file, or an upload that failed after its retries, is reported ERROR
with a message saying so in the final status report; after a failed upload
the rendered file is kept on the worker for ``job_output.KEEP_DAYS`` days (the
start-up sweep removes older ones, #552). Multi-frame jobs have no single
output path and keep the earlier behaviour (DONE after a successful exit).

While the manager is away, the upload and the report are kept and sent again
(``keep_sending``, #897). A picture that arrived stays on the manager, so then only
the report is sent again. When the worker stops before the result arrived, or
the manager's disk stays full, a finished job is handed back uncounted; a
failed or cancelled one is left to the manager's reconciliation. A job that gave
way to a person, or whose result found no room, is given back in the same way,
so a manager that is away does not make it a failed try.

The status report's ``last_output`` and ``error_message`` are bounded by
``report_limits`` (#260): the manager rejects larger request bodies. A failed
Blender job sends the end of its error output as well (#889).
"""
import datetime
import logging
import os

from shared.log_masking import mask

from sethlans_worker_agent import (
    api_extras, api_handler, blender_hand_back, config, executors, job_output, keep_sending, report_limits,
)
from sethlans_worker_agent.blender_stop import MANAGER_DISK_FULL, WORKER_SHUTDOWN
from sethlans_worker_agent.api_conflict import NO_LONGER_ASSIGNED, JobNoLongerAssigned
from sethlans_worker_agent.identity import snapshot as identity_snapshot
from sethlans_worker_agent.utils.render_time_parser import parse_render_time

logger = logging.getLogger(__name__)


def _remove_local_output(*file_paths):
    """Delete rendered files (and their emptied directories)."""
    for file_path in file_paths:
        if not file_path or not os.path.exists(file_path):
            continue
        try:
            os.remove(file_path)
            parent = os.path.dirname(file_path)
            if not os.listdir(parent):
                os.rmdir(parent)
        except OSError as e:
            logger.warning(f"Could not clean up output file: {e}")


def _remove_job_dir(job_id):
    """Delete the job's own output folder (#248)."""
    job_output.remove_job_output_dir(job_id)


def _relative_to_output(path):
    """The kept file's path under the worker's output folder (it starts with the job id)."""
    return os.path.relpath(path, config.WORKER_OUTPUT_DIR).replace(os.sep, '/')


def _finalize(success, was_canceled, job_id, path, thumbnail_path=None, window=None):
    """Decide the final status, upload the output (again during ``window``) and clean up.

    Returns:
        ``(status, error_message)``: ``error_message`` replaces the render's
        own when the output is missing or its upload failed (#249), else
        None. ``status`` is None when the manager rejected the upload with
        409 (job canceled, requeued or reassigned meanwhile, #217); then the
        local output is removed and no status must be reported.
    """
    if not success:
        _remove_job_dir(job_id)
        return ("CANCELED" if was_canceled else "ERROR"), None
    if not path:
        return "DONE", None  # multi-frame: no single output path; its frames stay in the job's folder
    if not os.path.isfile(path):
        _remove_job_dir(job_id)
        return "ERROR", f"Blender finished but produced no output file ({os.path.basename(path)})."
    try:
        uploaded = (window or keep_sending.once(job_id)).until_answered(
            lambda: api_handler.upload_render_output(job_id, path, thumbnail_path=thumbnail_path))
    except JobNoLongerAssigned:
        _remove_local_output(path, thumbnail_path)
        _remove_job_dir(job_id)
        return None, None
    if not uploaded:
        return "ERROR", ("The render finished but uploading its output failed; the file is kept in the "
                         f"worker's output folder for {job_output.KEEP_DAYS} days as {_relative_to_output(path)}.")
    _remove_local_output(path, thumbnail_path)
    _remove_job_dir(job_id)
    return "DONE", None


def _handle_yield_outcome(job_data, yield_monitor, grace_outcome, window):
    """Post yield event to manager and conditionally requeue.

    If ``grace_outcome`` is ``"finished"``, the frame completed
    during the grace period -- the yield event is recorded but the
    job is NOT requeued (it will be uploaded by the normal path).
    If ``"aborted"``, the process was killed and the job is requeued
    (asked again during ``window`` while the manager is away).
    """
    from sethlans_worker_agent.idle_detection import set_yield_cooldown
    from sethlans_worker_agent import system_monitor

    set_yield_cooldown()

    reason = yield_monitor.get_reason()
    if reason is None:
        return

    worker_uuid = identity_snapshot.stored_worker_uuid() if system_monitor.WORKER_ID else None
    job_id = job_data.get('id')
    progress = reason.progress

    if worker_uuid:
        api_handler.post_yield_event(
            worker_uuid=worker_uuid,
            reason=reason.reason,
            grace_outcome=grace_outcome,
            progress_at_yield=progress,
            job_id=job_id,
        )

    if grace_outcome == "aborted":
        window.hand_back(lambda: api_handler.post_yield_requeue(job_id, reason.reason))


def _render_time(result):
    """Executor-measured time, else parsed from stdout (Blender)."""
    if result.render_time_seconds is not None:
        return result.render_time_seconds
    return parse_render_time(result.stdout)


def _add_failure_kind(payload, result, output_error):
    """RT-12: the Unreal failure kind rides an ERROR report; an upload failure is a machine one, sent with no kind."""
    if payload["status"] == "ERROR" and result.failure_kind and not output_error:
        payload["failure_kind"] = result.failure_kind


def _hand_back_finished(job_data, result, release_reason, reason, window):
    """The finished ``result`` did not reach the manager: back to the queue (``window``), not counted as a failed try."""
    job_id = job_data.get('id')
    if not result.success:
        return
    if executors.supports_release(job_data.get('renderer')):
        window.hand_back(lambda: api_extras.release_job(job_id, release_reason))
    elif window.hand_back(lambda: blender_hand_back.hand_back(job_id, reason)):
        _remove_job_dir(job_id)


def report_result(job_data, result, job_processor, window=None):
    """Upload and report one result; ``window`` (``keep_sending.Window``) sends it again while the manager is away."""
    job_id = job_data.get('id')
    window = window or keep_sending.once(job_id)
    if result.stopped:
        blender_hand_back.hand_back(job_id, result.stop_reason)
        return
    if result.released:
        logger.info(f"Job {job_id} was handed back to the manager; not reporting a result.")
        return

    # Handle yield outcome (FR-7, FR-9)
    if result.was_yielded and result.yield_monitor is not None:
        _handle_yield_outcome(job_data, result.yield_monitor, result.grace_outcome, window)
        if result.grace_outcome == "aborted":
            # Safe after the requeue: the job's id stays in _unfinished_job_ids until this report ends, so
            # no claim of it can start rendering into this folder before it is removed.
            _remove_job_dir(job_id)
            return
        # grace_outcome == "finished": fall through to upload

    try:
        _send_result(job_data, result, job_processor, window)
    except keep_sending.SendingStopped:
        logger.warning("The worker stops before the result of job %s reached the manager.", job_id)
        _hand_back_finished(job_data, result, 'shutdown', WORKER_SHUTDOWN, keep_sending.once(job_id))
    except keep_sending.ManagerFull:
        logger.warning("The manager's disk had no room for the result of job %s; the job goes back to the queue.", job_id)
        _hand_back_finished(job_data, result, MANAGER_DISK_FULL, MANAGER_DISK_FULL, window)


def _send_result(job_data, result, job_processor, window):
    """Upload the output, report the status and note the job for the worker page."""
    job_id = job_data.get('id')
    # For the worker page only: the manager notes the end time by its own clock (#858).
    completed_at = datetime.datetime.now(
        datetime.timezone.utc).isoformat().replace('+00:00', 'Z')
    payload = {}
    render_time = _render_time(result)  # parsed from the full stdout
    if render_time is not None:
        payload["render_time_seconds"] = render_time
    final_status, output_error = _finalize(
        result.success, result.was_canceled, job_id, result.output_path,
        thumbnail_path=result.thumbnail_path, window=window,
    )
    if final_status is None:
        logger.info(
            f"Job {job_id} is no longer assigned to this worker; "
            f"not reporting a result."
        )
        return
    payload["status"] = final_status
    # Only Blender has an error output of its own here; that of a finished or cancelled job says nothing.
    payload["last_output"] = report_limits.output_with_errors(
        result.stdout, result.stderr if final_status == "ERROR" else '')
    # Masked, whatever it came from: the owner of the project reads it (#889). Bounded: the manager's limit (#260).
    reason = output_error or result.error_message
    payload["error_message"] = report_limits.bounded_head(mask(reason) if reason else reason)
    _add_failure_kind(payload, result, output_error)

    reported = window.until_answered(lambda: api_handler.update_job_status(job_id, payload))
    no_longer_ours = reported == NO_LONGER_ASSIGNED
    if no_longer_ours and final_status != "CANCELED":  # a cancelled job is still recorded below
        _remove_local_output(result.output_path, result.thumbnail_path)
        _remove_job_dir(job_id)
        return
    if reported:
        logger.info("Reported status '%s' for job %s.", payload['status'], job_id)

    with job_processor._recent_jobs_lock:
        job_processor._recent_jobs.append({
            'job_id': job_id, 'name': job_data.get('name', 'Unnamed Job'),
            'status': payload["status"],
            'render_time_seconds': render_time,
            'completed_at': completed_at,
        })
        if len(job_processor._recent_jobs) > 20:
            job_processor._recent_jobs[:] = job_processor._recent_jobs[-20:]
