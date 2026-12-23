# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Utility functions for assembling tiled render outputs.

This module contains the logic for stitching individual render tiles back together
into a single, high-resolution image using the Pillow library. It is designed
to be called (via ``transaction.on_commit``, see ``parent_dispatch``) once all
child render jobs are DONE.

Only stitching and writing the output file count as assembly: if they raise,
the parent goes to ERROR with a reason (issue #219).  Saving the status, the
``post_save`` parent refresh it fires, the thumbnail and the tile cleanup are
outside that ``try`` so a failure there never turns a finished image into an
assembly ERROR.
"""

import logging
import re
import io
from django.utils import timezone
from django.core.files.base import ContentFile
from django.db import DatabaseError, transaction
from django.db.models import Sum
from PIL import Image
from .models import Job, TiledJob, TiledJobStatus, JobStatus, AnimationFrame, AnimationFrameStatus
from .constants import FORMAT_EXTENSIONS, PILLOW_FORMAT_NAMES, RenderSettings
from . import tiling
from .image_utils import generate_thumbnail
from .parent_status import lock_parent
from .parent_status_rules import AssemblyError, assembly_failure_reason

logger = logging.getLogger(__name__)
TILE_COORD_REGEX = re.compile(r"_Tile_(\d+)_(\d+)$")


def _get_format_config(render_settings):
    """
    Extract Pillow format configuration from render_settings.

    Returns a tuple of (pillow_format, file_ext, image_mode, save_kwargs).
    """
    output_format = render_settings.get(
        RenderSettings.IMAGE_FILE_FORMAT, 'PNG'
    )
    pillow_format = PILLOW_FORMAT_NAMES.get(output_format, 'PNG')
    file_ext = FORMAT_EXTENSIONS.get(output_format, '.png')
    image_mode = 'RGB' if output_format in ('JPEG', 'BMP') else 'RGBA'

    save_kwargs = {}
    if output_format == 'JPEG':
        quality = render_settings.get(RenderSettings.IMAGE_QUALITY, 90)
        save_kwargs['quality'] = max(1, min(100, quality))

    return pillow_format, file_ext, image_mode, save_kwargs


def _stitch_tiles(jobs, size, tile_counts, render_settings):
    """Paste each tile job's output into one image.

    Tiles are placed on the same whole-pixel edges the spawners used
    (``tiling.tile_edges``, #392), and each tile must be exactly its edge
    span, otherwise ``AssemblyError`` (VO-TILE-3).

    Args:
        jobs: DONE tile jobs (names end in ``_Tile_<y>_<x>``).
        size: ``(width, height)`` of the final image (the effective size).
        tile_counts: ``(tile_count_x, tile_count_y)``.
        render_settings: parent render settings (output format).

    Returns:
        ``(image_bytes, file_ext)``.
    """
    pillow_format, file_ext, image_mode, save_kwargs = _get_format_config(render_settings)
    final_image = Image.new(image_mode, size)
    edges = (tiling.tile_edges(size[0], tile_counts[0]), tiling.tile_edges(size[1], tile_counts[1]))

    for job in jobs:
        match = TILE_COORD_REGEX.search(job.name)
        if not match:
            logger.warning(f"Could not parse tile coordinates from job name '{job.name}'. Skipping.")
            continue
        tile_y, tile_x = map(int, match.groups())
        _paste_tile(final_image, job, (tile_x, tile_y), edges, image_mode)

    buffer = io.BytesIO()
    final_image.save(buffer, format=pillow_format, **save_kwargs)
    return buffer.getvalue(), file_ext


def _paste_tile(final_image, job, tile_xy, edges, image_mode):
    """Check tile ``(x, y)``'s size and paste it at its edges.

    Blender's border y grows upward, so tile row ``y`` sits
    ``height - edge_y[y + 1]`` pixels from the top of the image.
    """
    tile_x, tile_y = tile_xy
    edges_x, edges_y = edges
    label = f"{tile_y}_{tile_x}"
    if tile_x >= len(edges_x) - 1 or tile_y >= len(edges_y) - 1:
        raise AssemblyError(f"Tile {label} is outside the {len(edges_x) - 1}x{len(edges_y) - 1} grid.")
    expected = (edges_x[tile_x + 1] - edges_x[tile_x], edges_y[tile_y + 1] - edges_y[tile_y])
    try:
        with Image.open(job.output_file.path) as tile_image:
            if tile_image.size != expected:
                raise AssemblyError(
                    f"Tile {label} is {tile_image.size[0]}x{tile_image.size[1]} px, "
                    f"expected {expected[0]}x{expected[1]}."
                )
            if image_mode == 'RGB':
                tile_image = tile_image.convert('RGB')
            final_image.paste(tile_image, (edges_x[tile_x], edges_y[-1] - edges_y[tile_y + 1]))
    except FileNotFoundError as exc:
        raise AssemblyError(f"The image of tile {label} is missing.") from exc
    except OSError as exc:
        # Pillow's own errors (not an image, truncated) carry no strerror.
        if exc.strerror is None:
            raise AssemblyError(f"The image of tile {label} could not be read.") from exc
        raise


def _save_status(obj, update_fields=None):
    """Save *obj*; a failing ``post_save`` parent refresh is only logged.

    ``save()`` writes the row first and then runs ``post_save`` (which, for
    an AnimationFrame, refreshes the parent Animation).  If the error came
    from that refresh, the row already holds the new status: log it and
    carry on (the parent catches up on the next child change, or a cascade
    requeue).  If the row itself was not written, re-raise.
    """
    try:
        obj.save(update_fields=update_fields)
    except DatabaseError:
        if not type(obj).objects.filter(pk=obj.pk, status=obj.status).exists():
            raise
        logger.exception(
            "%s saved as %s, but the post_save parent refresh failed.", obj, obj.status,
        )


def _finish(obj, assembling, update_fields):
    """Save the assembly outcome only if the row is still ``ASSEMBLING``; True when saved (#225).

    A row failed or claimed anew while the tiles were stitched keeps its
    state, and the image just written is removed again.
    """
    with transaction.atomic():
        current = lock_parent(type(obj), obj.pk)
        if current is not None and current.status == assembling:
            _save_status(obj, update_fields)
            return True
    logger.warning("%s is no longer assembling; the assembly result was discarded.", obj)
    if 'output_file' in update_fields:
        obj.output_file.delete(save=False)
    return False


def _thumbnail_and_cleanup(obj, completed_jobs, label):
    """Generate the thumbnail and delete tile files; failures only logged."""
    try:
        if obj.output_file and not obj.thumbnail:
            thumb_content = generate_thumbnail(obj.output_file)
            if thumb_content:
                obj.thumbnail.save(thumb_content.name, thumb_content, save=False)
                _save_status(obj, ['thumbnail'])
        logger.info(f"Successfully assembled and saved final image and thumbnail for {label}.")

        logger.info(f"Cleaning up {completed_jobs.count()} tile files for {label}.")
        job_ids_to_clear = []
        for job in completed_jobs:
            if job.output_file:
                job_ids_to_clear.append(job.id)
                job.output_file.delete(save=False)
        if job_ids_to_clear:
            Job.objects.filter(id__in=job_ids_to_clear).update(output_file=None)
        logger.info(f"Cleanup complete for {label}.")
    except Exception:
        logger.exception(f"Thumbnail or tile cleanup failed for {label}; status unchanged.")


def _frame_resolution(completed_jobs):
    """Final frame resolution, read from a child tile job's settings."""
    first_job = completed_jobs.first()
    if not first_job or not first_job.render_settings:
        raise AssemblyError("Cannot determine final resolution; first tile job has no render settings.")
    resolution_x = first_job.render_settings.get(RenderSettings.RESOLUTION_X)
    resolution_y = first_job.render_settings.get(RenderSettings.RESOLUTION_Y)
    if not resolution_x or not resolution_y:
        raise AssemblyError("Child job render settings are missing resolution data.")
    return resolution_x, resolution_y


def assemble_animation_frame_image(animation_frame_id):
    """
    Assembles completed tiles for a single animation frame and cleans up the tile files.

    This function is triggered when all child tile jobs for an `AnimationFrame`
    are done. It stitches the tiles, saves the final image, generates its
    thumbnail, and then deletes the individual source tile image files.
    """
    try:
        frame = AnimationFrame.objects.select_related('animation').get(id=animation_frame_id)
    except AnimationFrame.DoesNotExist:
        logger.error(f"Cannot assemble image: AnimationFrame with ID {animation_frame_id} not found.")
        return

    if frame.status != AnimationFrameStatus.ASSEMBLING:
        logger.info(f"{frame} is not claimed for assembly; nothing to do.")
        return
    logger.info(f"Starting image assembly for {frame}.")

    completed_jobs = frame.tile_jobs.filter(status=JobStatus.DONE).order_by('name')
    animation = frame.animation

    try:
        image_bytes, file_ext = _stitch_tiles(
            completed_jobs, _frame_resolution(completed_jobs),
            animation.get_tile_counts(), animation.render_settings,
        )
        file_name = f"anim_{animation.id}_frame_{frame.frame_number:04d}{file_ext}"
        frame.output_file.save(file_name, ContentFile(image_bytes, name=file_name), save=False)
    except Exception as e:
        logger.critical(f"A critical error occurred during image assembly for {frame}: {e}", exc_info=True)
        frame.status = AnimationFrameStatus.ERROR
        frame.error_message = assembly_failure_reason('Frame', e)
        # save() (not update()) so handle_animation_frame_completion runs
        # and the parent Animation can move to ERROR (issue #219).
        _finish(frame, AnimationFrameStatus.ASSEMBLING, ['status', 'error_message'])
        return

    frame.status = AnimationFrameStatus.DONE
    frame.error_message = ''
    frame.render_time_seconds = completed_jobs.aggregate(total=Sum('render_time_seconds'))['total'] or 0
    # Explicit fields (#225): *frame* was read before the stitching, so a
    # full-row save would overwrite edits made in the meantime.
    if _finish(frame, AnimationFrameStatus.ASSEMBLING, ['status', 'error_message', 'render_time_seconds', 'output_file']):
        _thumbnail_and_cleanup(frame, completed_jobs, str(frame))


def assemble_tiled_job_image(tiled_job_id):
    """
    Assembles completed tiles for a TiledJob and cleans up the tile files.

    This function is triggered when all child `Job`s are done. It assembles the
    image, saves it, generates a thumbnail, and then deletes the individual
    source tile image files from storage.
    """
    try:
        tiled_job = TiledJob.objects.get(id=tiled_job_id)
    except TiledJob.DoesNotExist:
        logger.error(f"Cannot assemble image: TiledJob with ID {tiled_job_id} not found.")
        return

    if tiled_job.status != TiledJobStatus.ASSEMBLING:
        logger.info(f"TiledJob {tiled_job.id} is not claimed for assembly; nothing to do.")
        return
    logger.info(f"Starting image assembly for TiledJob '{tiled_job.name}' (ID: {tiled_job.id}).")

    completed_jobs = tiled_job.jobs.filter(status=JobStatus.DONE).order_by('name')

    try:
        # The effective size (VO-TILE-6): the size every tile was rendered at.
        try:
            size = tiling.tiled_render_size(
                tiled_job.final_resolution_x, tiled_job.final_resolution_y,
                tiled_job.render_settings,
            )
        except ValueError as exc:  # our own text, about the job's settings
            raise AssemblyError(str(exc)) from exc
        image_bytes, file_ext = _stitch_tiles(
            completed_jobs, size,
            (tiled_job.tile_count_x, tiled_job.tile_count_y),
            tiled_job.render_settings,
        )
        file_name = f"tiled_job_{str(tiled_job.id)[:8]}_final{file_ext}"
        tiled_job.output_file.save(file_name, ContentFile(image_bytes, name=file_name), save=False)
    except Exception as e:
        logger.critical(f"A critical error occurred during image assembly for TiledJob ID {tiled_job.id}: {e}",
                        exc_info=True)
        tiled_job.status = TiledJobStatus.ERROR
        tiled_job.error_message = assembly_failure_reason('Tile', e)
        tiled_job.completed_at = timezone.now()
        _finish(tiled_job, TiledJobStatus.ASSEMBLING, ['status', 'error_message', 'completed_at'])
        return

    tiled_job.status = TiledJobStatus.DONE
    tiled_job.error_message = ''
    tiled_job.completed_at = timezone.now()
    # Explicit fields (#225): see assemble_animation_frame_image.
    if _finish(tiled_job, TiledJobStatus.ASSEMBLING, ['status', 'error_message', 'completed_at', 'output_file']):
        _thumbnail_and_cleanup(tiled_job, completed_jobs, f"TiledJob {tiled_job.id}")
