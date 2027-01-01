# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The parent of a single deleted job (issue #862).

``DELETE /api/jobs/<id>/`` may remove one piece of a larger render: a tile,
a frame, a tile of a frame, or a piece or sound job of a sequence version.
Nothing else would tell the parent, so :func:`refresh_parent_of_deleted`
gives it the state its remaining pieces give, in the delete's transaction.

:func:`refuse_while_building` comes before the delete (#929): the job's file
goes with its row, so a build that reads it must end first.

It is called by that one view and is no delete signal: deleting an
animation, tiled job, version, asset or project removes its jobs by cascade
and must not refresh rows that are being deleted.

Lock order: the caller holds the Job row, then the parents are locked as
everywhere (``parent_status.py``, ``sequence_status.py``).  A worker that
finishes the last other piece at the same moment waits on the same parent
row, so whichever comes second counts the other's write.
"""

from django.db import transaction
from django.db.models import Q

from ..constants import UnrealKind
from ..constants_sequence import SOUND_RENDER_DELETED
from ..constants_video import VideoStatus
from ..models import Animation, AnimationFrame, AnimationVideo, SequenceShot, SequenceSubmission, TiledJob
from ..parent_dispatch import dispatch_parents
from ..parent_status import lock_parent
from .animation_video_writes import Refused
from .sequence_status import covered_indexes, refresh_submission

STILL_BUILDING = "A file made from this job is still being built; delete the job once the build has ended."


def is_piece_of_parent(job):
    """Whether ``job`` belongs to a tiled job, an animation or a sequence version."""
    return any((job.tiled_job_id, job.animation_id, job.animation_frame_id, job.sequence_submission_id))


def _sound_cuts(job):
    """The shots whose sound is cut from the sound job ``job``."""
    return SequenceShot.objects.filter(
        submission=job.sequence_submission_id, start_frame__gte=job.start_frame, end_frame__lte=job.end_frame + 1)


def _is_read_by_a_build(job):
    """Lock what is made from the piece ``job`` and say whether that is being built now."""
    for model, pk in ((TiledJob, job.tiled_job_id), (AnimationFrame, job.animation_frame_id)):
        if pk is not None:
            parent = lock_parent(model, pk)
            return parent is not None and parent.status == VideoStatus.ASSEMBLING
    if job.animation_id is not None:
        lock_parent(Animation, job.animation_id)  # a video is claimed under this lock
        return AnimationVideo.objects.filter(animation=job.animation_id, status=VideoStatus.ASSEMBLING).exists()
    if job.unreal_kind == UnrealKind.AUDIO:
        lock_parent(SequenceSubmission, job.sequence_submission_id)
        return _sound_cuts(job).filter(sound_status=VideoStatus.ASSEMBLING).exists()
    return False


def refuse_while_building(job):
    """Raise :class:`Refused` (409) while a file is built from the locked ``job``: its delete removes what is read."""
    if _is_read_by_a_build(job):
        raise Refused(409, STILL_BUILDING)


def refresh_parent_of_deleted(job):
    """Refresh the parent of the deleted ``job`` (its locked copy, read before the delete)."""
    if job.sequence_submission_id is None:
        dispatch_parents([(job.tiled_job_id, job.animation_id, job.animation_frame_id)])
    elif job.unreal_kind == UnrealKind.AUDIO:
        _sound_deleted(job)
    else:
        refresh_submission(job.sequence_submission_id, covered_indexes(job))


def _sound_deleted(job):
    """The sound cuts that still needed the deleted sound job fail; then the whole version is refreshed."""
    with transaction.atomic():
        submission = lock_parent(SequenceSubmission, job.sequence_submission_id)
        if submission is None:
            return
        if not submission.cancel_requested:
            _sound_cuts(job).filter(Q(sound_status=None) | Q(sound_status=VideoStatus.PENDING)).update(
                sound_status=VideoStatus.ERROR, sound_error=SOUND_RENDER_DELETED)
        refresh_submission(submission.pk)
