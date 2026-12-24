# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A Blender job: the installed Blender, the job's scene scope, the render
command and its result.

Script generation is in render_script.py; the subprocess part is in
blender_run.py; thumbnail passes in blender_thumbnail.py.

**Scene scope (Blender scenes SC-WK-4).** Everything after the Blender
lookup runs inside ``scene_cache.acquire(...)``: the render, every early
return, the stop paths and the EXR/HDR thumbnail pass. The scope's exit
checks the cached entry, removes the job's work copy and releases the
the entry, exactly once, however the job ended. When the entry changed during
the job, its output is deleted; a success or an ordinary failure is replaced
by a hand-back with ``scene_changed`` (never DONE), while a stop, cancel or
yield keeps its own outcome (Blender review m3). A scene whose cache entry
cannot be published right now (``SceneEntryBusy``, C23-4) is handed back
with ``scene_changed`` too.

The job's Blender version is reference-counted from right after its lookup
until the scope ends, so a version sync cannot delete it while the scene
downloads (Blender review m2).
"""
import datetime
import logging
import os
import tempfile

from sethlans_worker_agent import config, scene_cache
from sethlans_worker_agent import job_output
from sethlans_worker_agent import scene_guard_script, scene_precheck
from sethlans_worker_agent import blender_failure, blender_run, blender_stop, gpu_device_script
from sethlans_worker_agent.blender_run import (  # noqa: F401 - re-exported for callers and tests
    _last_output_lines, _output_lock, get_last_output_line,
)
from sethlans_worker_agent.format_utils import cli_format_name, get_format_and_extension
from sethlans_worker_agent.project_archive.abort import Abort
from sethlans_worker_agent.project_archive.errors import AbortedError
from sethlans_worker_agent.render_script import generate_render_config_script
from sethlans_worker_agent.tool_manager import tool_manager_instance

logger = logging.getLogger(__name__)
_STOPPED_RESULT = (False, False, False, "", "", blender_stop.STOPPED_MESSAGE, None, None, None, None)


def _failure(message):
    return (False, False, False, "", "", message, None, None, None, None)


def _requested_version(job_data):
    # Use effective_blender_version (which resolves project defaults)
    # when no explicit blender_version override is set on the job.
    effective = job_data.get('effective_blender_version') or {}
    return effective.get('resolved_version', job_data.get('blender_version'))


def _write_script(job_data, reservation):
    """The render settings script's path; raises when it cannot be generated.

    A guarded job (anything but ``scene_guard: false``) also gets the scene guard (UR-SC-4): at the end of
    the script, and as a registration script beside it that runs before the scene is read. Both need the
    work copy's folder in ``job_data`` (``scene_guard_script.WORK_ROOT_KEY``).
    """
    os.makedirs(config.WORKER_TEMP_DIR, exist_ok=True)
    guard = scene_guard_script.guard_for(job_data)
    script_content = generate_render_config_script(
        job_data.get('id'), job_data.get('render_engine', 'CYCLES'), job_data.get('render_device', 'CPU'),
        job_data.get('render_settings', {}), reservation=reservation, scene_guard=guard)
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', suffix='.py', delete=False, dir=config.WORKER_TEMP_DIR) as f:
        f.write(script_content)
    if guard:
        scene_guard_script.write_register_script(f.name, guard)
    logger.debug(f"Generated override script at {f.name}:\n{script_content}")
    return f.name


def _command(job_data, blender_to_use, blend_path, reservation, script_path, resolved_output_pattern,
             blender_format):
    command = [blender_to_use, "--factory-startup", "--disable-autoexec", "-b"]
    if scene_guard_script.guarded(job_data):  # registered before the scene is read, so it runs before evaluation
        command.extend(blender_failure.python_script_args(scene_guard_script.register_path_for(script_path)))
    command.append(blend_path)
    from sethlans_worker_agent.blender_thread_cap import maybe_add_threads_flag
    maybe_add_threads_flag(command, job_data.get('id'), reservation)
    command.extend(blender_failure.python_script_args(script_path))  # stops on a failing script (#240)
    command.extend(["-o", resolved_output_pattern, "-F", cli_format_name(blender_format)])
    start_frame, end_frame = job_data.get('start_frame', 1), job_data.get('end_frame', 1)
    if start_frame == end_frame:
        command.extend(["-f", str(start_frame)])
    else:
        command.extend(["-s", str(start_frame), "-e", str(end_frame), "-a"])
    return command


def _render(job_data, blender_to_use, blend_path, reservation, yield_monitor_factory, manual_stop_event,
            shutdown_event, work_root=None):
    """Script, command, run and result, inside the scene scope (the version is acquired by the caller)."""
    logger.info(f"Using Blender executable: {blender_to_use}")
    job_data[scene_guard_script.WORK_ROOT_KEY] = work_root  # for the scene guard, also in the thumbnail pass
    if scene_guard_script.guarded(job_data):  # UR-SC-4: read the whole work copy before Blender starts
        try:
            problem = scene_precheck.check(work_root, blend_path)
        except ValueError as e:
            problem = str(e)
        if problem:
            logger.error(f"[Job {job_data.get('id')}] {problem}")
            return _failure(problem)
    try:
        resolved_output_pattern = job_output.resolve_output_pattern(
            job_data.get('output_file_pattern'), job_data.get('id'))
    except ValueError as e:
        logger.error(f"[Job {job_data.get('id')}] {e}")
        return _failure(str(e))
    job_output.remove_job_output_dir(job_data.get('id'))  # a leftover of an earlier try of this job
    os.makedirs(os.path.dirname(resolved_output_pattern), exist_ok=True)
    try:
        script_path = _write_script(job_data, reservation)
    except Exception as e:
        error_msg = f"Failed to generate render settings script: {e}"
        logger.error(error_msg)
        return _failure(error_msg)
    blender_format, _ext = get_format_and_extension(job_data.get('render_settings', {}))
    command = _command(job_data, blender_to_use, blend_path, reservation, script_path, resolved_output_pattern,
                       blender_format)
    logger.info(f"Running Command: {' '.join(command)}")
    outcome = blender_run.run_process(
        command, blend_path, job_data, yield_monitor_factory=yield_monitor_factory,
        manual_stop_event=manual_stop_event, shutdown_event=shutdown_event,
        resolved_output_pattern=resolved_output_pattern, temp_script_path=script_path)
    return blender_run.collect_result(
        outcome, job_data, blender_path=blender_to_use, blend_path=blend_path, blender_format=blender_format,
        resolved_output_pattern=resolved_output_pattern, reservation=reservation, shutdown_event=shutdown_event)


def _already_stopped(job_data, result) -> bool:
    """A stop mark, a user cancel or an artist yield: an outcome the scene check must not replace (m3).

    A success (also one finished in a yield's grace time) is always replaced: it is never reported DONE.
    """
    return not result[0] and bool(job_data.get(blender_stop.STOPPED_KEY) or result[1] or result[2])


def _scene_changed(job_data, result):
    """SC-WK-4: the scene changed during the job: delete its output; hand a success or failure back."""
    job_id = job_data.get('id')
    thumbnail = result[7]
    if thumbnail and os.path.isfile(thumbnail):
        os.remove(thumbnail)
    if _already_stopped(job_data, result):  # m3: keep the stop, cancel or yield; only drop its output
        logger.warning(f"[Job {job_id}] Its scene changed on disk during the job; output deleted.")
        blender_stop.remove_partial_output(job_data)
        return result[:6] + (None, None) + result[8:]
    logger.warning(f"[Job {job_id}] Its scene changed on disk during the job; output deleted, job handed back.")
    job_data[blender_stop.STOPPED_KEY] = blender_stop.SCENE_CHANGED
    return _STOPPED_RESULT


def _abandoned(job_data, shutdown_event) -> bool:
    """#690: the worker shuts down and this job was stopped, so its output goes and the scope must end quickly.

    A render that finished first is still reported, and a job that only lost its card is not in a hurry:
    both keep the full scene check.
    """
    return bool(job_data.get(blender_stop.STOPPED_KEY)) and blender_stop.worker_is_stopping(shutdown_event)


def _run_in_scene(job_data, blender_to_use, reservation, yield_monitor_factory, manual_stop_event,
                  shutdown_event):
    """The scene scope around the render (SC-WK-3, SC-WK-4); returns the 10-tuple."""
    job_id = job_data.get('id')
    try:
        with scene_cache.acquire(job_data.get('asset'), job_id, Abort(shutdown=shutdown_event)) as scene:
            if blender_stop.stopped_before_start(shutdown_event, job_id, job_data):  # #247: no new render
                scene.abandoned = _abandoned(job_data, shutdown_event)
                return _STOPPED_RESULT
            result = _render(job_data, blender_to_use, scene.blend_path, reservation, yield_monitor_factory,
                             manual_stop_event, shutdown_event, work_root=scene.work_root)
            scene.abandoned = _abandoned(job_data, shutdown_event)
    except scene_cache.SceneEntryBusy:  # C23-4: hand back; counted by the manager, so repeats can still ERROR
        job_data[blender_stop.STOPPED_KEY] = blender_stop.SCENE_CHANGED
        return _STOPPED_RESULT
    except scene_cache.SceneError as exc:
        logger.error(f"[Job {job_id}] {exc}")
        return _failure(str(exc))
    except AbortedError:  # a stop while the scene was fetched or checked
        blender_stop.stopped_before_start(shutdown_event, job_id, job_data)
        return _STOPPED_RESULT
    if scene.changed:
        return _scene_changed(job_data, result)
    return result


def execute_blender_job(job_data, reservation=None,
                        yield_monitor_factory=None,
                        manual_stop_event=None,
                        shutdown_event=None):
    """Execute a Blender render job as a subprocess.

    Args:
        reservation: The job's capacity.SlotReservation. Its ``device_used``
            decides CPU or GPU and its copy of the cards is the only card
            input (FR-CB-1); None renders on the CPU.
        yield_monitor_factory: Optional callable(blender_pid) that creates
            and starts a YieldMonitor. Called after the subprocess launches.
        shutdown_event: The worker's shutdown event. The job's own stop
            event (``blender_stop.register_card_stop``) is checked with it
            at every stop point: before the scene is fetched, while it is
            fetched or checked, before the render, during it, in the yield
            abort check, after it and in the thumbnail pass.

    The job path never downloads Blender (BS-WK-11): when the job's exact
    version is not installed, no render starts and the job is handed back
    with ``blender_version_missing`` (``blender_hand_back``).

    Returns (success, was_canceled, was_yielded, stdout, stderr,
             error_msg, output_path, thumbnail_path, yield_monitor,
             grace_outcome).
    """
    job_id = job_data.get('id')
    now_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
    logger.info(f"[Job {job_id}] Received '{job_data.get('name', 'Unnamed Job')}'. Started at {now_utc}.")
    gpu_device_script.log_gpu_assignment(job_id, reservation)
    shutdown_event = blender_stop.job_stop(shutdown_event, job_data)  # also this job's own stop (FR-CL-5)
    if blender_stop.stopped_before_start(shutdown_event, job_id, job_data):  # #247: before any download
        return _STOPPED_RESULT
    version = _requested_version(job_data)
    blender_to_use = tool_manager_instance.get_blender_executable_path(version)
    if not blender_to_use:  # BS-WK-11: installed versions only; hand the job back
        logger.warning(f"[Job {job_id}] Blender {version} is not installed; handing the job back.")
        job_data[blender_stop.STOPPED_KEY] = blender_stop.BLENDER_VERSION_MISSING
        return _STOPPED_RESULT
    if blender_stop.stopped_before_start(shutdown_event, job_id, job_data):  # a stop during the lookup
        return _STOPPED_RESULT
    # m2: a reference count on this version, taken before the scene download, keeps a version
    # sync from deleting it while the scene downloads or Blender renders.
    tool_manager_instance.acquire_version(version)
    try:
        return _run_in_scene(job_data, blender_to_use, reservation, yield_monitor_factory, manual_stop_event,
                             shutdown_event)
    finally:
        tool_manager_instance.release_version(version)
