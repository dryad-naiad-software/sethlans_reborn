# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker-side EXR/HDR thumbnail generation via a second Blender render pass.

Pillow cannot read EXR or HDR files, so the manager cannot generate
thumbnails server-side for these formats. This module runs a low-resolution
PNG render pass after a successful primary EXR/HDR render and returns the
path to the resulting thumbnail file.

The thumbnail pass is best-effort: if it fails, the primary job still
succeeds with no thumbnail.
"""
import logging
import os
import subprocess
import tempfile
import threading

from sethlans_worker_agent import config
from sethlans_worker_agent import blender_process, env_cleanup, job_output
from sethlans_worker_agent.blender_stop import job_stop, popen_group_kwargs, wait_or_stop
from sethlans_worker_agent.blender_failure import (
    describe_blender_failure, python_script_args, request_recheck_if_check_failed,
)
from sethlans_worker_agent import scene_guard_script
from sethlans_worker_agent.render_script import generate_render_config_script

logger = logging.getLogger(__name__)


def _round_even(n):
    """Round a number to the nearest even integer."""
    return int(round(n / 2.0) * 2)


RES_X, RES_Y = 'render.resolution_x', 'render.resolution_y'

# Blender scenes SC-TH-1: a job without resolution keys renders at the scene's own size, so the
# thumbnail is sized inside Blender from the scene's resolution_x/_y and resolution_percentage
# (RNA names verified in the spec's table, rna_scene.cc), with the same rule as _build_thumbnail_settings.
SCENE_SIZE_SCRIPT = """
# Thumbnail size from the scene's own resolution and scale (no resolution keys in the job).
for scene in bpy.data.scenes:
    _r = scene.render
    _x = _r.resolution_x * _r.resolution_percentage // 100
    _y = _r.resolution_y * _r.resolution_percentage // 100
    _tx = int(round(min(480, max(256, _x)) / 2.0) * 2)
    _ty = int(round((_tx * _y / _x if _x > 0 else _tx * 9 / 16) / 2.0) * 2)
    _r.resolution_x, _r.resolution_y, _r.resolution_percentage = _tx, max(2, _ty), 100
"""


def uses_scene_size(render_settings) -> bool:
    """True when the job sends no resolution: the thumbnail reads the scene's own size (SC-TH-1)."""
    return not (RES_X in render_settings and RES_Y in render_settings)


def _build_thumbnail_settings(render_settings, render_engine):
    """
    Build a fresh render_settings dict for the thumbnail pass.

    Only reads resolution dimensions from the primary render_settings
    to compute scaled thumbnail dimensions. All other keys are set
    from scratch to avoid inheriting EXR color depth, JPEG quality,
    or custom resolution percentages. Without both resolution keys no
    resolution is set here: ``SCENE_SIZE_SCRIPT`` sizes the thumbnail from
    the scene inside Blender (SC-TH-1).
    """
    thumb_settings = {
        'render.image_settings.file_format': 'PNG',
        'render.image_settings.color_depth': '8',
    }
    if not uses_scene_size(render_settings):
        orig_x, orig_y = render_settings[RES_X], render_settings[RES_Y]
        thumb_x = _round_even(min(480, max(256, orig_x)))  # clamp width: at least 256px, at most 480px
        if orig_x > 0:  # scale height proportionally, preserving aspect ratio
            thumb_y = _round_even(thumb_x * orig_y / orig_x)
        else:
            thumb_y = _round_even(thumb_x * 9 / 16)
        thumb_settings.update({RES_X: thumb_x, RES_Y: max(2, thumb_y), 'render.resolution_percentage': 100})

    # Reduce Cycles samples for fast preview
    if render_engine == 'CYCLES':
        thumb_settings['cycles.samples'] = 32

    return thumb_settings


def _build_thumbnail_output_pattern(resolved_output_pattern):
    """
    Build the thumbnail output file pattern from the primary pattern.

    Replaces the filename stem with a thumb_ prefix and changes the
    extension to .png. Example:
        input:  /output/my_render_####.exr
        output: /output/thumb_my_render_####.png
    """
    dir_part = os.path.dirname(resolved_output_pattern)
    base = os.path.basename(resolved_output_pattern)
    stem, _ = os.path.splitext(base)
    thumb_name = f"thumb_{stem}.png"
    return os.path.join(dir_part, thumb_name)


def render_exr_hdr_thumbnail(
    job_data, blender_path, blend_file_path,
    start_frame, resolved_output_pattern, reservation, stop_event=None
):
    """
    Execute a low-resolution PNG thumbnail render pass for EXR/HDR jobs.

    Builds a fresh render_settings dict from scratch, re-applies GPU
    device configuration, and runs Blender as a subprocess.

    Args:
        job_data: The full job data dict.
        blender_path: Path to the Blender executable.
        blend_file_path: Path to the .blend file.
        start_frame: The frame number to render.
        resolved_output_pattern: The primary render output pattern.
        reservation: The job's capacity.SlotReservation, or None. Its
            ``device_used`` and cards decide the device, as for the render.
        stop_event: The worker's shutdown event (or already joined with
            the job's own stop event, ``blender_stop.job_stop``); when either
            is set during the pass, its process tree is stopped (#247, FR-CL-5).

    Returns:
        Path to the rendered thumbnail PNG file, or None on failure.
    """
    job_id = job_data.get('id')
    render_engine = job_data.get('render_engine', 'CYCLES')
    render_device = job_data.get('render_device', 'CPU')
    render_settings = job_data.get('render_settings', {})

    logger.info(
        f"[Job {job_id}] Starting EXR/HDR thumbnail render pass."
    )

    thumb_settings = _build_thumbnail_settings(
        render_settings, render_engine
    )
    thumb_output = _build_thumbnail_output_pattern(
        resolved_output_pattern
    )

    stop_event = job_stop(stop_event, job_data)  # the job's own stop too (FR-CL-5)
    if stop_event is not None and stop_event.is_set():  # #247: no new Blender during a stop
        logger.info(f"[Job {job_id}] Stopping: skipping the thumbnail pass.")
        return None
    temp_script_path = None
    try:
        # Generate config script with thumbnail settings, re-applying
        # GPU configuration since --factory-startup resets preferences.
        guard = scene_guard_script.guard_for(job_data)
        script_content = generate_render_config_script(
            job_id, render_engine, render_device, thumb_settings,
            reservation=reservation, scene_guard=guard,
        )
        if uses_scene_size(render_settings):
            script_content += SCENE_SIZE_SCRIPT

        os.makedirs(config.WORKER_TEMP_DIR, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode='w', encoding='utf-8', suffix='.py', delete=False,
            dir=config.WORKER_TEMP_DIR
        ) as f:
            temp_script_path = f.name
            f.write(script_content)
        if guard:
            scene_guard_script.write_register_script(temp_script_path, guard)

        command = [
            blender_path, "--factory-startup", "--disable-autoexec", "-b",
            *(python_script_args(scene_guard_script.register_path_for(temp_script_path)) if guard else ()),
            blend_file_path, *python_script_args(temp_script_path),
            "-o", thumb_output, "-F", "PNG",
            "-f", str(start_frame),
        ]

        logger.info(
            f"[Job {job_id}] Thumbnail command: {' '.join(command)}"
        )

        popen_kwargs = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "encoding": 'utf-8',
            "errors": 'surrogateescape',
            "cwd": os.path.dirname(blend_file_path),
            "env": env_cleanup.clean_env_for_blender(blend_file_path),
        }
        popen_kwargs.update(popen_group_kwargs())  # own process group/session (#247)

        process = blender_process.popen(command, **popen_kwargs)  # ends with the worker (#610)

        # Read output without manager polling (short render); a worker
        # shutdown still stops it (#247).
        stdout_lines, stderr_lines = [], []
        stdout_t = threading.Thread(
            target=_drain_stream,
            args=(process.stdout, stdout_lines),
            daemon=True,
        )
        stderr_t = threading.Thread(
            target=_drain_stream,
            args=(process.stderr, stderr_lines),
            daemon=True,
        )
        stdout_t.start()
        stderr_t.start()

        return_code = wait_or_stop(process, stop_event, job_id, job_data)
        # A stop the OS refused leaves the pipes open: keep a shutdown inside its limit (#554).
        join_seconds = 1 if return_code is None and process.poll() is None else 10
        stdout_t.join(timeout=join_seconds)
        stderr_t.join(timeout=join_seconds)
        if return_code is None:  # stopped: drop any partial thumbnail
            partial = job_output.frame_path(thumb_output, start_frame)
            if os.path.isfile(partial):
                os.remove(partial)
            return None

        if return_code != 0:
            # Best-effort: a failed GPU device check (#238), a failed
            # settings script (#240) or any other error only drops the
            # thumbnail, never the primary job.
            stderr_text = "".join(stderr_lines)
            reason = describe_blender_failure(return_code, stderr_text, "".join(stdout_lines))
            # A failed device check may mean a stale card list (#239).
            request_recheck_if_check_failed(return_code, stderr_text)
            logger.warning(
                f"[Job {job_id}] Thumbnail render failed: {reason}"
            )
            return None

        # Resolve the actual thumbnail file path
        thumb_path = job_output.frame_path(thumb_output, start_frame)
        if os.path.exists(thumb_path):
            logger.info(
                f"[Job {job_id}] Thumbnail generated: {thumb_path}"
            )
            return thumb_path

        logger.warning(
            f"[Job {job_id}] Thumbnail file not found at "
            f"{thumb_path} after successful render."
        )
        return None

    except Exception as e:
        logger.warning(
            f"[Job {job_id}] Thumbnail render pass failed: {e}"
        )
        return None
    finally:
        if temp_script_path and os.path.exists(temp_script_path):
            os.remove(temp_script_path)
            scene_guard_script.remove_register_script(temp_script_path)


def _drain_stream(stream, output_list):
    """Read all lines from a stream into a list, then close it."""
    try:
        for line in iter(stream.readline, ''):
            output_list.append(line)
    finally:
        stream.close()
