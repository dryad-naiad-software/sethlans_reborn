# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The tiles of a tiled job or a tiled animation, as a repair of it needs them (issue #642).

* :func:`find_unusable_tiles` and :func:`find_gone_tiles` read files: call
  them before a transaction, never while rows are locked.
* :func:`failed_assemblies`, :func:`lacks_tiles` and
  :func:`frames_lacking_tiles` only read the database.
"""

import logging
import os

from django.conf import settings
from django.db.models import Count

from .. import tiling
from ..constants import TilingConfiguration
from ..models import AnimationFrame, AnimationFrameStatus, Job, JobStatus, TiledJob, TiledJobStatus
from ..models.upload_paths import project_media_dir
from ..parent_status_rules import AssemblyError, is_assembly_failure
from ..tile_images import frame_resolution, read_tile, tile_position
from .render_action_rules import lacks_places
from .row_locks import lock_own_rows

logger = logging.getLogger(__name__)

TILE_DELETED_JOB = "A tile of this job was deleted; create the job again."
TILE_DELETED_ANIMATION = "A tile of this animation was deleted; create the animation again."
STORAGE_AWAY = "The manager's media folder cannot be reached, so the tile images cannot be checked; try again later."


class StorageAway(Exception):
    """The project's media folder is not there, so a missing file says nothing about a tile (HTTP 409)."""


def _check_storage(project_id):
    """Raise ``StorageAway`` unless the project's media folder is there (an unmounted disk or share)."""
    if not os.path.isdir(os.path.join(settings.MEDIA_ROOT, project_media_dir(project_id))):
        raise StorageAway(STORAGE_AWAY)


def failed_assemblies(parent, lock=False):
    """The assemblies of ``parent`` that failed: ``{frame pk: frame}``, or ``{None: tiled job}``.

    ``lock`` locks the rows ``FOR UPDATE`` in ascending pk order; lock the tile
    jobs first (the lock order of ``parent_status.py``).
    """
    if isinstance(parent, TiledJob):
        rows = TiledJob.objects.filter(pk=parent.pk, status=TiledJobStatus.ERROR)
    else:
        rows = AnimationFrame.objects.filter(animation_id=parent.pk, status=AnimationFrameStatus.ERROR)
    if lock:
        rows = lock_own_rows(rows)
    return {
        None if isinstance(parent, TiledJob) else row.pk: row
        for row in rows.order_by('pk') if is_assembly_failure(row.error_message)
    }


def lacks_tiles(tiled_job):
    """An unfinished tiled job with fewer tile rows than places in its grid: it can never be assembled."""
    rows = Job.objects.filter(tiled_job_id=tiled_job.pk).count()
    return lacks_places(tiled_job.status, rows, tiled_job.tile_count_x * tiled_job.tile_count_y)


def frames_lacking_tiles(animation):
    """The pks of the unfinished frames with fewer tile rows than places in the grid."""
    if animation.tiling_config == TilingConfiguration.NONE:
        return set()
    tile_x, tile_y = animation.get_tile_counts()
    return set(lacking_frames([animation.pk], tile_x * tile_y).values_list('pk', flat=True))


def lacking_frames(animation_ids, places):
    """The unfinished frames of these animations, all with ``places`` tiles a frame, that have fewer tile rows."""
    frames = AnimationFrame.objects.filter(animation__in=animation_ids).exclude(status=AnimationFrameStatus.DONE)
    return frames.order_by().values('pk').annotate(tiles=Count('tile_jobs')).filter(tiles__lt=places)


def _grid_of(parent, row, done):
    """The tile edges the assembly of ``row`` uses; raises ValueError where the assembly could not tell either."""
    if isinstance(parent, TiledJob):
        size = tiling.tiled_render_size(row.final_resolution_x, row.final_resolution_y, row.render_settings)
        counts = (row.tile_count_x, row.tile_count_y)
    else:
        size = frame_resolution(done)
        counts = parent.get_tile_counts()
    return tiling.tile_edges(size[0], counts[0]), tiling.tile_edges(size[1], counts[1])


def _unusable(job, position, edges):
    """Whether the assembly could not use ``job``'s image; False when in doubt."""
    if not job.output_file:
        return True
    try:
        read_tile(job.output_file.path, position, edges).close()
    except AssemblyError:
        return True
    except Exception:
        logger.warning("Could not check the image of tile job %s; it is kept.", job.pk, exc_info=True)
    return False


def find_unusable_tiles(parent):
    """The DONE tiles of ``parent``'s failed assemblies that must be rendered again.

    Nothing is read unless an assembly of ``parent`` failed.

    Returns:
        ``{job pk: the file name that was judged, '' for none}``.

    Raises:
        StorageAway: a tile looks unusable and the media folder is not there.
    """
    found = {}
    for frame_id, row in failed_assemblies(parent).items():
        jobs = row.jobs if frame_id is None else row.tile_jobs
        done = jobs.filter(status=JobStatus.DONE).order_by('name')
        try:
            edges = _grid_of(parent, row, done)
        except ValueError:  # the settings give no size: no tile can be judged
            continue
        for job in done:
            position = tile_position(job.name)
            if position is None or position[0] >= len(edges[0]) - 1 or position[1] >= len(edges[1]) - 1:
                continue
            if _unusable(job, position, edges):
                found[job.pk] = job.output_file.name or ''
    if found:
        _check_storage(parent.project_id)
    return found


def _is_gone(job):
    """True only when the file is certainly not there (disk or permission trouble is not that)."""
    try:
        os.stat(job.output_file.path)
    except FileNotFoundError:
        return True
    except Exception:
        logger.warning("Could not look for the image of tile job %s.", job.pk, exc_info=True)
    return False


def find_gone_tiles(model, pk):
    """``{(job pk, file name)}`` of the DONE tiles whose file is not in the storage.

    ``model`` is ``TiledJob`` or ``Animation`` (then the tiles of its frames in ERROR).

    Raises:
        StorageAway: a file looks gone and the media folder is not there.
    """
    if model is TiledJob:
        jobs = Job.objects.filter(tiled_job_id=pk)
    else:
        jobs = Job.objects.filter(animation_id=pk, animation_frame__status=AnimationFrameStatus.ERROR)
    jobs = jobs.filter(status=JobStatus.DONE).exclude(output_file='').exclude(output_file__isnull=True)
    gone = {(job.pk, job.output_file.name) for job in jobs.only('pk', 'output_file') if _is_gone(job)}
    if gone:
        project_id = model.objects.filter(pk=pk).values_list('project_id', flat=True).first()
        if project_id is not None:
            _check_storage(project_id)
    return gone
