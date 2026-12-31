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
"""

from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from ..constants import TilingConfiguration
from ..job_transitions import canceled_fields
from ..models import Animation, AnimationFrame, AnimationFrameStatus, Job, JobStatus
from ..parent_status import lock_parent, take_write_lock
from .id_slices import id_slices
from .render_action_rules import OPEN_STATUSES, render_cancel_refusal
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
    """The unfinished frames that lost a tile have ended; ``requeue/`` opens them again."""
    canceled = Job.objects.filter(animation_frame=OuterRef('pk'), status=JobStatus.CANCELED)
    unfinished = (AnimationFrameStatus.PENDING, AnimationFrameStatus.RENDERING)
    for chunk in id_slices(frame_ids):
        AnimationFrame.objects.filter(Exists(canceled), pk__in=chunk, status__in=unfinished).update(
            status=AnimationFrameStatus.ERROR, error_message=FRAME_CANCELED)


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
        count = pieces.filter(status__in=OPEN_STATUSES).update(**canceled_fields(now))
        _end_frames(frame_ids)
        model.objects.filter(pk=parent.pk).update(status=JobStatus.CANCELED, completed_at=now, error_message='')
    return count
