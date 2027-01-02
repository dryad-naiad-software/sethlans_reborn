# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The request-side writes of animation videos (video-output spec VO-VID-5, VO-VID-6).

Make another video (:func:`create_video`), retry a failed one
(:func:`retry_video`) and delete one (:func:`delete_video`).  Each runs in
one transaction that follows the VO-VID lock rule: the Animation row is
locked first (``parent_status.lock_parent``), then the video row is read
or written, so at most one video per animation is ``PENDING`` or
``ASSEMBLING`` and the DONE claim (``parent_dispatch``) cannot race them.

A refusal is a :class:`Refused` (an HTTP status and the ``error`` text),
raised only after the transaction ends; a settings error raises DRF's
``ValidationError`` (400) and rolls the transaction back.  A build thread
starts only on commit (``video_assembler.schedule_build``, ``robust``), and
a file is removed only on commit (``video_build_files.remove_stored_video``:
the ``media_remove`` file rule, then the emptied ``videos/<id>/`` folder; a
failure is logged, and what is left is removed by a start sweep,
``media_sweep``, VO-DEL-6, once it is 30 days old).

A ``PENDING`` video of a DONE animation is an orphan of a DONE claim that
did not run.  A create or retry that finds one claims it (VO-VID-4) and
starts its build, then answers 409 "still being built"; it never blocks
the animation for good.
"""

import logging

from django.db import transaction

from ..constants import RenderSettings
from ..constants_video import VideoStatus
from ..models import Animation, AnimationVideo, JobStatus
from ..models.upload_paths import animation_video_dir, animation_video_name
from ..parent_status import lock_parent
from ..serializers.animation_videos import validated_video_settings
from ..video_build_files import remove_stored_video
from .row_locks import lock_own_rows
from .unused_ids import create_with_unused_folder

logger = logging.getLogger(__name__)

ANIMATION_GONE = "Animation not found."
VIDEO_GONE = "Video not found."
NOT_DONE = "Videos can be made once every frame is done."
BUILDING = "A video of this animation is still being built."
NOT_ERROR = "Video assembly can only be retried when status is ERROR."
DELETE_BUILDING = "This video is still being built; delete it once the build has ended."


class Refused(Exception):
    """A request refused under the locks: ``status`` and the ``error`` text."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _schedule(video_id):
    from ..video_assembler import schedule_build
    schedule_build(video_id)


def _building(animation, exclude=None):
    """Whether another video of the DONE ``animation`` is being built (read under the Animation lock).

    An orphan ``PENDING`` video is claimed here and its build starts on commit.
    """
    rows = AnimationVideo.objects.filter(animation_id=animation.pk)
    if exclude is not None:
        rows = rows.exclude(pk=exclude)
    if rows.filter(status=VideoStatus.ASSEMBLING).exists():
        return True
    pending = rows.filter(status=VideoStatus.PENDING).values_list('pk', flat=True).first()
    if pending is None:
        return False
    if AnimationVideo.objects.filter(pk=pending, status=VideoStatus.PENDING).update(status=VideoStatus.ASSEMBLING):
        logger.info("Video %d of the DONE animation %d was still PENDING; its build starts now.", pending, animation.pk)
        _schedule(pending)
    return True


def _remove_on_commit(names):
    for name in sorted(name for name in set(names) if name):
        transaction.on_commit(lambda name=name: remove_stored_video(name), robust=True)


def _outcome(result):
    """Raise a :class:`Refused` result (after its transaction ended); return anything else."""
    if isinstance(result, Refused):
        raise result
    return result


def insert_video(animation, **values):
    """The new video row of ``animation``, in the caller's transaction; its folder is not there yet (#948)."""
    return create_with_unused_folder(
        lambda: AnimationVideo.objects.create(animation=animation, **values),
        lambda video: animation_video_dir(animation, video.pk))


def _create(animation_id, video_settings, animations):
    if not animations.filter(pk=animation_id).exists():  # the caller's scope first, then the lock
        return Refused(404, ANIMATION_GONE)
    animation = lock_parent(Animation, animation_id)
    if animation is None or not animations.filter(pk=animation_id).exists():  # again: the owner may have changed
        return Refused(404, ANIMATION_GONE)
    if animation.status != JobStatus.DONE:
        return Refused(409, NOT_DONE)
    if _building(animation):
        return Refused(409, BUILDING)
    file_format = (animation.render_settings or {}).get(RenderSettings.IMAGE_FILE_FORMAT, 'PNG')
    settings = validated_video_settings(video_settings, file_format)
    video = insert_video(animation, settings=settings, status=VideoStatus.ASSEMBLING)
    _schedule(video.pk)
    return video


def create_video(animation_id, video_settings, animations):
    """VO-VID-5: make another video of the DONE animation ``animation_id``; returns the new row.

    ``animations`` is the caller's scoped Animation queryset: an animation
    outside it is not found.
    """
    with transaction.atomic():
        result = _create(animation_id, video_settings, animations)
    video = _outcome(result)
    logger.info("Video %d of animation %d created; its build starts.", video.pk, animation_id)
    return video


def _locked(video):
    """The locked ``(animation, video row)`` of ``video``, Animation first; ``(None, None)`` when gone."""
    animation = lock_parent(Animation, video.animation_id)
    row = lock_own_rows(AnimationVideo.objects).filter(pk=video.pk).first()
    if animation is None or row is None:
        return None, None
    return animation, row


def _retry(video):
    animation, row = _locked(video)
    if row is None:
        return Refused(404, VIDEO_GONE)
    if row.status != VideoStatus.ERROR:
        return Refused(400, NOT_ERROR)
    if animation.status != JobStatus.DONE:
        return Refused(409, NOT_DONE)
    if _building(animation, exclude=row.pk):
        return Refused(409, BUILDING)
    AnimationVideo.objects.filter(pk=row.pk).update(
        status=VideoStatus.ASSEMBLING, error='', file='', completed_at=None)
    _remove_on_commit([animation_video_name(animation, row.pk, row.settings['container']), row.file.name])
    _schedule(row.pk)
    row.refresh_from_db()  # read in the transaction: a delete right after the commit cannot fail the answer
    return row


def retry_video(video):
    """VO-VID-6: build the ``ERROR`` video ``video`` again with its own settings; returns the row."""
    with transaction.atomic():
        result = _retry(video)
    return _outcome(result)


def _delete(video):
    animation, row = _locked(video)
    if row is None:
        return Refused(404, VIDEO_GONE)
    if row.status == VideoStatus.ASSEMBLING:
        return Refused(409, DELETE_BUILDING)
    AnimationVideo.objects.filter(pk=row.pk).delete()
    # Its recorded file, and the VO-VID-10 name too: a record step that failed after the move left a file there.
    _remove_on_commit([row.file.name, animation_video_name(animation, row.pk, row.settings['container'])])
    return row


def delete_video(video):
    """VO-VID-6: delete the video ``video`` unless it is being built; its file goes on commit."""
    with transaction.atomic():
        result = _delete(video)
    row = _outcome(result)
    logger.info("Video %d of animation %d deleted.", row.pk, row.animation_id)
