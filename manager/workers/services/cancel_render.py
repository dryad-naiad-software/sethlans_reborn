# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``POST animations/<id>/cancel/`` and ``tiled-jobs/<id>/cancel/`` (#874).

Every waiting, paused or running piece is canceled; the finished ones and their files stay.  A worker that
renders one notices as with every cancel: its job is no longer its own.

Lock order, in one transaction: the Job rows in ascending id, all of them, so a requeue or a claim at the
same moment is either seen or waits; then, for an animation in tiles, its AnimationFrame rows in ascending
id; then the parent row (``parent_status.py``).

A frame whose tiles are all finished is joined to its end and kept.  When nothing is open any more the
cancel is refused: the render has ended, or only the joining of its pictures is left.

``projects/<id>/cancel_all_jobs/`` cancels the jobs of many renders at once and ends those renders the same
way, through :func:`end_parents`.
"""

from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from ..constants import TilingConfiguration
from ..job_transitions import canceled_fields
from ..models import Animation, AnimationFrame, AnimationFrameStatus, Job, JobStatus, RecordResult, TiledJob, TiledJobStatus
from ..parent_status import lock_parent, take_write_lock
from .id_slices import id_slices
from .render_action_rules import OPEN_STATUSES, render_cancel_refusal
from .render_records import record_exits
from .row_locks import lock_own_rows

FRAME_CANCELED = "This frame was canceled."


class CancelRefused(Exception):
    """Nothing of the render is left to cancel (HTTP 409)."""


def _lock_frames(parent):
    if not isinstance(parent, Animation) or parent.tiling_config == TilingConfiguration.NONE:
        return []
    frames = AnimationFrame.objects.filter(animation_id=parent.pk)
    return list(lock_own_rows(frames).order_by('pk').values_list('pk', flat=True))


def _end_frames(frame_ids):
    """The unfinished frames that lost a tile and have none open have ended; ``requeue/`` opens them again."""
    tiles = Job.objects.filter(animation_frame=OuterRef('pk'))
    canceled, still_open = tiles.filter(status=JobStatus.CANCELED), tiles.filter(status__in=OPEN_STATUSES)
    unfinished = (AnimationFrameStatus.PENDING, AnimationFrameStatus.RENDERING)
    for chunk in id_slices(frame_ids):
        AnimationFrame.objects.filter(
            Exists(canceled), ~Exists(still_open), pk__in=chunk, status__in=unfinished,
        ).update(status=AnimationFrameStatus.ERROR, error_message=FRAME_CANCELED)


def _end(model, child_field, ids, frame_ids, now):
    """Write the end of the locked parents ``ids`` and of their locked frames ``frame_ids``.

    A parent that is DONE or being joined, or that has an open job (requeued meanwhile), is left alone.
    """
    _end_frames(frame_ids)
    still_open = Job.objects.filter(**{child_field: OuterRef('pk')}, status__in=OPEN_STATUSES)
    for chunk in id_slices(ids):
        model.objects.filter(~Exists(still_open), pk__in=chunk).exclude(
            status__in=(JobStatus.DONE, TiledJobStatus.ASSEMBLING),
        ).update(status=JobStatus.CANCELED, completed_at=now, error_message='')


def _lock(model, ids):
    for chunk in id_slices(ids):
        list(lock_own_rows(model.objects.filter(pk__in=chunk)).order_by('pk').values_list('pk', flat=True))


def _not_canceled(model, ids):
    return {pk for chunk in id_slices(ids)
            for pk in model.objects.filter(pk__in=chunk).exclude(status=JobStatus.CANCELED).values_list('pk', flat=True)}


def end_parents(rows, now):
    """End the animations and tiled jobs whose open jobs a bulk cancel has just canceled (#874).

    Call it in the transaction of that cancel, which holds the Job rows.  Locks the tiled jobs, then the
    frames, then the animations, each in ascending id, as ``parent_dispatch.dispatch_parents`` does.  The
    number of queries does not grow with the number of parents (one more per slice of ids).

    Args:
        rows: ``(tiled_job_id, animation_id, animation_frame_id, sequence_submission_id)`` of the canceled jobs.
        now: the ``completed_at`` of those jobs.

    Returns:
        The rows whose parent is not canceled now (sequence versions too), for ``dispatch_parents``.
    """
    rows = list(rows)
    tiled_ids, animation_ids, frame_ids = (sorted({row[column] for row in rows if row[column]}) for column in range(3))
    for model, ids in ((TiledJob, tiled_ids), (AnimationFrame, frame_ids), (Animation, animation_ids)):
        _lock(model, ids)
    _end(TiledJob, 'tiled_job', tiled_ids, [], now)
    _end(Animation, 'animation', animation_ids, frame_ids, now)
    tiled_left, animations_left = _not_canceled(TiledJob, tiled_ids), _not_canceled(Animation, animation_ids)
    return [row for row in rows if row[0] in tiled_left or row[1] in animations_left or row[3]]


def cancel_render(parent, child_field, still_visible):
    """Cancel the animation or tiled job ``parent``; returns how many pieces were canceled.

    Args:
        child_field: the ``Job`` foreign key that points at it.
        still_visible: called under the locks; ``False`` when the row left the caller's scope meanwhile.

    Raises:
        DoesNotExist (of the model): it is gone, or no longer the caller's.
        CancelRefused: it has ended, or nothing of it waits or renders.
    """
    model = type(parent)
    with transaction.atomic():
        pieces = Job.objects.filter(**{child_field: parent.pk})
        take_write_lock(pieces)  # SQLite: a write transaction from the first statement
        statuses = [status for _pk, status in lock_own_rows(pieces).order_by('pk').values_list('pk', 'status')]
        frame_ids = _lock_frames(parent)
        locked = lock_parent(model, parent.pk)
        if locked is None or not still_visible():
            raise model.DoesNotExist
        refusal = render_cancel_refusal(locked.status, sum(status in OPEN_STATUSES for status in statuses))
        if refusal is not None:
            raise CancelRefused(refusal)
        now = timezone.now()
        record_exits(pieces, RecordResult.CANCELED, ended_at=now)
        count = pieces.filter(status__in=OPEN_STATUSES).update(**canceled_fields(now))
        _end(model, child_field, [parent.pk], frame_ids, now)
    return count
