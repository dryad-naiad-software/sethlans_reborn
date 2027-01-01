# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``DELETE /api/assets/<id>/`` with the locks taken first (issues #288, #899).

:func:`delete_asset`, in one transaction and before Django's delete
collector runs:

1. locks the scene's rows in the shared order.  A renderer with measurement
   records (Unreal): ``delete_locks.lock_for_delete`` (Project, Job, Worker,
   records, SequenceDiscovery, SequenceSubmission); any other (Blender):
   ``delete_locks.lock_renders`` (Job, TiledJob, AnimationFrame,
   Animation).  A video build locks its Animation or SequenceSubmission row
   before it writes, so it waits for the delete, or the delete for it;
2. refuses with 409 while, read under those locks, a tiled image, an
   animation frame, a video or a sound file made from the scene is being
   built, as the project delete does: the build would be lost without a word;
3. writes the render history of the running jobs (#885) and deletes.

On commit the files of its renders (``deleted_files``, #929), the folders of its
versions and the scene file (up to 10 GiB) are removed; a failure, such as a file
in use on Windows, is logged and left to the start sweep, which removes it
once it is 30 days old (``media_sweep_age``, #927).
"""

import logging
from functools import partial

from django.db import transaction

from ..constants_video import VideoStatus
from ..models import (
    Animation, AnimationFrame, AnimationFrameStatus, AnimationVideo, Job, RecordResult, SequenceSubmission, TiledJob,
    TiledJobStatus,
)
from ..renderers import UnsupportedRendererError, strategy_for_source_type
from . import media_remove, sequence_delete
from .animation_video_writes import Refused
from .deleted_files import remove_animations
from .delete_locks import lock_for_delete, lock_renders
from .media_sweep_age import KEEP_UNKNOWN_DAYS
from .render_records import record_exits

logger = logging.getLogger(__name__)

STILL_BUILDING = ("An image, video or sound file made from this scene is still being built; "
                  "delete the scene once the build has ended.")


def remove_deleted_scene(name):
    """Remove a deleted asset's scene file (review D-M5); never raises, the start sweep is the fallback."""
    try:
        gone = media_remove.remove_scene_file(name)
    except (OSError, ValueError) as exc:
        logger.warning("Not removing a deleted asset's scene file: %s", exc.__class__.__name__)
        return
    if not gone:
        logger.warning("A deleted asset's scene file stays; a server start removes it once it is %s days old.",
                       KEEP_UNKNOWN_DAYS)


def _lock(asset, jobs):
    """Step 1; False when the asset's project was deleted meanwhile (the asset went with it)."""
    try:
        strategy = strategy_for_source_type(asset.source_type)
    except UnsupportedRendererError:
        strategy = None
    if strategy is not None and strategy.supports('pilot_measurement'):
        # ``project_id``, never the lazy ``asset.project``: a project deleted
        # meanwhile is found under the lock (``lock_for_delete``).
        return lock_for_delete(strategy, asset.project_id, jobs, asset=asset)
    lock_renders(jobs, asset=asset)
    return True


def _building(asset):
    """Step 2: whether an image, video or sound file made from the asset is being built."""
    return (AnimationVideo.objects.filter(animation__asset=asset, status=VideoStatus.ASSEMBLING).exists()
            or TiledJob.objects.filter(asset=asset, status=TiledJobStatus.ASSEMBLING).exists()
            or AnimationFrame.objects.filter(animation__asset=asset, status=AnimationFrameStatus.ASSEMBLING).exists()
            or bool(sequence_delete.with_a_build(SequenceSubmission.objects.filter(asset=asset).values('pk'))))


def _delete(asset):
    jobs = Job.objects.filter(asset=asset)
    if not _lock(asset, jobs):
        return None
    if _building(asset):
        return Refused(409, STILL_BUILDING)
    record_exits(jobs, RecordResult.CANCELED)
    scene_name = asset.blend_file.name if asset.blend_file else ''
    project_id = asset.project_id
    versions = list(SequenceSubmission.objects.filter(asset=asset).order_by('pk').values_list('pk', flat=True))
    remove_animations(Animation.objects.filter(asset=asset), TiledJob.objects.filter(asset=asset),
                      jobs.filter(sequence_submission=None))  # a version's files all lie in its folder
    asset.delete()
    if versions:
        transaction.on_commit(partial(sequence_delete.remove_folders, project_id, versions), robust=True)
    if scene_name:
        transaction.on_commit(partial(remove_deleted_scene, scene_name), robust=True)
    return None


def delete_asset(asset):
    """Delete ``asset`` (an instance) after the locks; returns a :class:`Refused` or ``None``."""
    with transaction.atomic():
        return _delete(asset)
