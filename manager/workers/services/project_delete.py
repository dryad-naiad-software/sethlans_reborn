# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``DELETE /api/projects/<id>/`` with its locks, refusals and files
(video-output VO-DEL-2, VO-DEL-5).

:func:`delete_project`, for every renderer, in one transaction:

1. Locks, by renderer:

   - a renderer with measurement records (Unreal):
     ``delete_locks.lock_for_delete``, D15 order, as before;
   - Blender: the Project row, then (``take_write_lock`` first, for
     SQLite) the project's Job rows, its TiledJob rows, its AnimationFrame
     rows and its Animation rows, each ascending by pk.  That is the parent
     refresh's order (Job, then TiledJob or frame, then Animation) and the
     animation delete's (chunk 4), so no writer waits on a row this delete
     holds while holding one it wants.  The TiledJob and frame locks are an
     addition to the spec's Job-then-Animation order: they make the
     ASSEMBLING reads below stable and hold every parent row the collector
     deletes.

   A project gone by then raises ``Project.DoesNotExist`` (404).
2. Refuses with 409 (:class:`Refused`) while, read under those locks, a
   job of the project is ``RENDERING``, or an animation video, a tiled job,
   an animation frame or a sequence version or shot item is
   ``ASSEMBLING``.  With the Animation rows held no video can be claimed,
   created or retried meanwhile (VO-VID lock rule).
3. Deletes the project (Django's collector).
4. On commit (``robust=True``) removes ``MEDIA_ROOT/assets/<project uuid>``
   and ``MEDIA_ROOT/sequences/<project uuid>``, and for a Blender project
   ``SCENE_ROOT/<project uuid>`` (Blender scenes SC-UP-10, which amends
   VO-DEL-5), through :mod:`.media_remove` (a link there is removed as a
   link only), and nothing else.  A failure is logged; what is left is
   removed by the next start sweep (``media_sweep``).
"""

import logging
import uuid

from django.db import transaction

from ..constants import Renderer
from ..constants_video import VideoStatus
from ..models import (
    Animation, AnimationFrame, AnimationFrameStatus, AnimationVideo, Asset, Job, JobStatus, Project,
    SequenceShot, SequenceSubmission, TiledJob, TiledJobStatus,
)
from ..parent_status import take_write_lock
from ..renderers import UnsupportedRendererError, get_strategy
from . import media_remove
from .animation_video_writes import Refused
from .delete_locks import lock_for_delete
from .row_locks import lock_own_rows
from .sequence_delete import items_assembling

logger = logging.getLogger(__name__)

STILL_RENDERING = "A render of this project is still running; cancel its jobs first."
STILL_BUILDING = "A file of this project is still being built; try again when it is done."
# The project's own folders under MEDIA_ROOT, each named by the project's uuid (VO-DEL-1, FR-SV-1).
MEDIA_FOLDERS = ('assets', 'sequences')


def _measures_pilots(renderer):
    """Whether the renderer's jobs can carry measurement records (as ``job_pilot_actions.measures_pilots``)."""
    try:
        return get_strategy(renderer).supports('pilot_measurement')
    except UnsupportedRendererError:
        return False


def _jobs(project_pk):
    # ``asset_id__in`` (a subquery, not a join): MariaDB's plain FOR UPDATE would also lock the Asset rows.
    return Job.objects.filter(asset_id__in=Asset.objects.filter(project_id=project_pk).values('pk'))


def _lock_by_pk(queryset):
    list(lock_own_rows(queryset).order_by('pk').values_list('pk', flat=True))


def _lock_blender(project_pk):
    """Project, Job, TiledJob, AnimationFrame, Animation rows, each by pk; False if the project is gone."""
    if lock_own_rows(Project.objects.filter(pk=project_pk)).first() is None:
        return False
    jobs = _jobs(project_pk)
    take_write_lock(jobs)
    _lock_by_pk(jobs)
    _lock_by_pk(TiledJob.objects.filter(project_id=project_pk))
    _lock_by_pk(AnimationFrame.objects.filter(
        animation_id__in=Animation.objects.filter(project_id=project_pk).values('pk')))
    _lock_by_pk(Animation.objects.filter(project_id=project_pk))
    return True


def _lock(project_pk, renderer):
    if _measures_pilots(renderer):
        return lock_for_delete(get_strategy(renderer), project_pk, _jobs(project_pk), project=Project(pk=project_pk))
    return _lock_blender(project_pk)


def _building(project_pk):
    """Whether a file of the project is being built (an item ``ASSEMBLING``)."""
    animations = Animation.objects.filter(project_id=project_pk).values('pk')
    building = items_assembling()
    return (AnimationVideo.objects.filter(animation_id__in=animations, status=VideoStatus.ASSEMBLING).exists()
            or TiledJob.objects.filter(project_id=project_pk, status=TiledJobStatus.ASSEMBLING).exists()
            or AnimationFrame.objects.filter(
                animation_id__in=animations, status=AnimationFrameStatus.ASSEMBLING).exists()
            or SequenceSubmission.objects.filter(building, project_id=project_pk).exists()
            or SequenceShot.objects.filter(
                building, submission_id__in=SequenceSubmission.objects.filter(project_id=project_pk).values('pk'),
            ).exists())


def _refusal(project_pk):
    if _jobs(project_pk).filter(status=JobStatus.RENDERING).exists():
        return Refused(409, STILL_RENDERING)
    if _building(project_pk):
        return Refused(409, STILL_BUILDING)
    return None


def remove_project_folders(project_pk):
    """VO-DEL-2 step 4: remove ``assets/<uuid>`` and ``sequences/<uuid>``; returns how many are gone.

    Each failure is logged (``media_remove`` logs the reason) and left for
    the next start sweep; nothing outside those two folders is touched.
    """
    name = str(uuid.UUID(str(project_pk)))
    gone = 0
    for root_name in MEDIA_FOLDERS:
        try:
            removed = media_remove.remove_folder(root_name, name)
        except ValueError as exc:
            logger.warning("Not removing %s/%s of deleted project: %s", root_name, name, exc)
            continue
        if removed:
            gone += 1
            logger.info("Removed %s/%s of deleted project %s.", root_name, name, name)
        else:
            logger.warning("Could not remove %s/%s of deleted project %s; the next start sweep removes it.",
                           root_name, name, name)
    return gone


def remove_scene_folder(project_pk):
    """SC-UP-10: remove ``SCENE_ROOT/<uuid>`` of a deleted Blender project; returns whether it is gone."""
    name = str(uuid.UUID(str(project_pk)))
    try:
        gone = media_remove.remove_scene_folder(name)
    except ValueError as exc:
        logger.warning("Not removing the scene folder %s of deleted project: %s", name, exc)
        return False
    if gone:
        logger.info("Removed the scene folder of deleted project %s.", name)
    else:
        logger.warning("Could not remove the scene folder of deleted project %s; the next start sweep removes it.",
                       name)
    return gone


def _remove_files(project_pk, renderer):
    remove_project_folders(project_pk)
    if renderer == Renderer.BLENDER:
        remove_scene_folder(project_pk)


def delete_project(project_pk):
    """VO-DEL-2: delete the project with its rows locked first, then (after commit) its media folders.

    Raises:
        Project.DoesNotExist: the project is gone (404).
        Refused: a job is RENDERING or a file is being built (409, ``message`` is the ``error`` text).
    """
    with transaction.atomic():
        # Read before the lock: the renderer never changes after create, and under READ COMMITTED (Django's
        # default isolation on PostgreSQL and MySQL) a project deleted after this read is found gone by the lock below.
        renderer = Project.objects.filter(pk=project_pk).values_list('renderer', flat=True).first()
        if renderer is None or not _lock(project_pk, renderer):
            raise Project.DoesNotExist
        refused = _refusal(project_pk)
        if refused is not None:
            raise refused
        Project.objects.filter(pk=project_pk).delete()
        transaction.on_commit(lambda: _remove_files(project_pk, renderer), robust=True)
    logger.info("Deleted project %s.", project_pk)
