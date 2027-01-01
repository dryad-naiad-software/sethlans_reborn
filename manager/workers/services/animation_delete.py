# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``DELETE /api/animations/<id>/`` with the locks taken first (video-output
VO-VID lock rule).

Django's delete collector removes child rows (jobs, frames, videos) before
the Animation row, the reverse of the order every video writer uses
(Animation, then video) and of the parent refresh (Job, then frame, then
Animation).  On PostgreSQL and MySQL that can deadlock against a video
create, retry, delete, build write or DONE claim.  :func:`delete_animation`
therefore takes, in one transaction and before the collector runs:

1. the animation's Job rows (tile jobs too), by pk;
2. its AnimationFrame rows, by pk;
3. the Animation row (``lock_parent``); gone means nothing to delete;

then refuses with 409 while one of its videos is ``ASSEMBLING`` (as the
project delete does, ``project_delete``), and deletes; the files of the rows go
on commit (``deleted_files``, #929).  Every row the collector
deletes is then already held by this transaction, in the shared order.
"""

from django.db import transaction

from ..constants_video import VideoStatus
from ..models import Animation, AnimationFrame, AnimationVideo, Job, RecordResult
from ..parent_status import lock_parent, take_write_lock
from .animation_video_writes import Refused
from .deleted_files import remove_animations
from .render_records import record_exits
from .row_locks import lock_own_rows

VIDEO_BUILDING = "A video of this animation is still being built; delete the animation once the build has ended."


def with_a_build(animation_ids):
    """The ids among ``animation_ids`` with a video being built: such an animation is not deleted."""
    return set(AnimationVideo.objects.filter(
        animation__in=animation_ids, status=VideoStatus.ASSEMBLING).values_list('animation_id', flat=True))


def _lock_ids(queryset):
    return list(lock_own_rows(queryset).order_by('pk').values_list('pk', flat=True))


def _delete(animation):
    jobs = Job.objects.filter(animation_id=animation.pk)
    take_write_lock(jobs)  # SQLite: the write lock before the first read
    _lock_ids(jobs)
    _lock_ids(AnimationFrame.objects.filter(animation_id=animation.pk))
    if lock_parent(Animation, animation.pk) is None:
        return None
    if with_a_build([animation.pk]):
        return Refused(409, VIDEO_BUILDING)
    record_exits(jobs, RecordResult.CANCELED)
    remove_animations(Animation.objects.filter(pk=animation.pk), jobs)
    animation.delete()
    return None


def delete_animation(animation):
    """Delete ``animation`` (an instance) after the locks; returns a :class:`Refused` or ``None``."""
    with transaction.atomic():
        return _delete(animation)
