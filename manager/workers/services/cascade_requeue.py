# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Which child jobs a cascade requeue of a tiled job or animation sends back to the queue.

Besides the ERROR/CANCELED children these are the DONE tiles of a failed
assembly whose image cannot be used (issue #642; judged beforehand by
``tile_check.find_unusable_tiles``).
"""

from django.db.models import Q

from ..constants import UnrealKind
from ..models import JobStatus, TiledJob
from .render_action_rules import REQUEUEABLE
from .row_locks import lock_own_rows
from .tile_check import (
    TILE_DELETED_ANIMATION, TILE_DELETED_JOB, failed_assemblies, frames_lacking_tiles, lacks_tiles,
)


class RequeueRefused(Exception):
    """A tile row was deleted, so nothing a requeue does could help (HTTP 409)."""


def lock_jobs_to_requeue(parent, children, unusable):
    """Lock ``children`` to be requeued in ascending pk order (issue #413); return their pks.

    A tile in ``unusable`` (``{pk: file name}``) is taken only if, under the
    locks, it is still DONE with that file and its assembly is still failed:
    an assembly retry running at the same moment keeps its tiles.  Pilots are
    never requeued: the measurement retry replaces them (FR-PM-9).

    Run inside ``transaction.atomic()``.

    Raises:
        RequeueRefused: a tile row of the tiled job is gone, or tile rows of an
            animation are gone and its other frames have nothing to requeue.
    """
    wanted = REQUEUEABLE
    if unusable:
        wanted |= Q(status=JobStatus.DONE)
    rows = list(
        lock_own_rows(children.filter(wanted).exclude(unreal_kind=UnrealKind.PILOT))
        .order_by('pk').values_list('pk', 'status', 'output_file', 'animation_frame_id')
    )
    # Tile jobs first, then their parent rows (the order of parent_status.py).
    failed = failed_assemblies(parent, lock=True) if unusable else {}
    broken_frames = set()
    if isinstance(parent, TiledJob):
        current = TiledJob.objects.filter(pk=parent.pk).first()  # None: deleted while the files were read
        if current is not None and lacks_tiles(current):
            raise RequeueRefused(TILE_DELETED_JOB)
    else:
        broken_frames = frames_lacking_tiles(parent)
    ids = [
        pk for pk, status, name, frame_id in rows
        if frame_id not in broken_frames
        and (status != JobStatus.DONE or (frame_id in failed and unusable.get(pk) == (name or '')))
    ]
    if broken_frames and not ids:
        raise RequeueRefused(TILE_DELETED_ANIMATION)
    return ids
