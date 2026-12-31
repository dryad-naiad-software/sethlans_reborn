# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Writing the render history (#885).

Every place that takes a job out of RENDERING calls :func:`record_exits` in its transaction, with the job rows
locked, **before** it writes them: the function reads the tries from the database, where the machine and the
start are not cleared yet.  It picks the jobs itself: the claimed ones that are RENDERING, and only renders (no
memory test, shot reading or sound job).  So a caller may name jobs that wait or have ended.

A second record of one claim is ignored by the database.  An error here is logged and the exit goes on; only when
the error has already undone the caller's transaction is it raised, since the exit would be lost in silence.

Locks: none but the caller's.  The reads are plain and the table has no constraint to another one.  Without the lock
a bulk cancel and a finish of the same claim deadlock on the unique key.
"""

import logging

from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q
from django.utils import timezone

from ..constants import Renderer, UnrealKind
from ..constants_sequence import PIECE_SHOTS_KEY
from ..models import Job, JobStatus, PieceKind, RecordResult, RenderRecord, SequenceShot
from ..parent_status import take_write_lock
from ..tile_images import tile_position
from .row_locks import lock_own_rows

logger = logging.getLogger(__name__)

RECORDS_KEPT_DAYS = 90
_BATCH = 500
# What a new status of a RENDERING job makes of its try; a job that is QUEUED again needs to be told.
RESULT_OF = {
    JobStatus.DONE: RecordResult.DONE,
    JobStatus.ERROR: RecordResult.FAILED,
    JobStatus.CANCELED: RecordResult.CANCELED,
}
_RENDER_NAMES = ('animation__name', 'tiled_job__name', 'sequence_submission__name', 'name')


def _cut_shot():
    """Whether a shot of the version reaches over the frames of the piece."""
    first, last = OuterRef('start_frame'), OuterRef('end_frame')  # ``last`` inclusive, a shot's end exclusive
    return Exists(SequenceShot.objects.filter(
        Q(start_frame__lt=first) | Q(end_frame__gt=last + 1),
        submission=OuterRef('sequence_submission'), start_frame__lte=last, end_frame__gt=first))


def _shots(row):
    settings = row['render_settings'] if isinstance(row['render_settings'], dict) else {}
    indexes = [shot[0] for shot in settings.get(PIECE_SHOTS_KEY) or []]
    if not indexes:
        return {}
    first, last = min(indexes), max(indexes)
    return {'first_shot': first, 'last_shot': last, 'part_of_shot': first == last and row['cut']}


def _piece(row):
    """The fields that name the piece."""
    if row['sequence_submission']:
        return {'piece_kind': PieceKind.SHOTS, **_shots(row)}
    if not row['tiled_job'] and not row['animation_frame']:
        return {'piece_kind': PieceKind.FRAME if row['animation'] else PieceKind.IMAGE, 'frame': row['start_frame']}
    column, tile_row = tile_position(row['name']) or (None, None)
    return {'piece_kind': PieceKind.TILE if row['tiled_job'] else PieceKind.FRAME_TILE,
            'frame': row['start_frame'], 'tile_row': tile_row, 'tile_column': column}


def _record(row, result, seconds, ended_at):
    engine = row['render_engine'] if row['renderer'] == Renderer.BLENDER else ''
    return RenderRecord(
        project_id=row['project_pk'], project_name=row['project_name'], job_id=row['pk'],
        claim_generation=row['claim_generation'], render_name=next(row[name] for name in _RENDER_NAMES if row[name]),
        worker_id=row['assigned_worker'], worker_name=row['worker_name'] or '', renderer=row['renderer'],
        render_engine=engine, device=row['claim_device'], started_at=row['started_at'], ended_at=ended_at,
        seconds=seconds, result=result, **_piece(row))


def _write(jobs, result, seconds, ended_at):
    tries = jobs.filter(
        status=JobStatus.RENDERING, unreal_kind=UnrealKind.RENDER, started_at__isnull=False,
    ).order_by().values(
        'pk', 'claim_generation', 'renderer', 'render_engine', 'render_settings', 'claim_device', 'started_at',
        'start_frame', 'assigned_worker', 'animation', 'tiled_job', 'animation_frame', 'sequence_submission',
        *_RENDER_NAMES, project_pk=F('asset__project'), project_name=F('asset__project__name'),
        worker_name=F('assigned_worker__name'), cut=_cut_shot())
    rows = [_record(row, result, seconds, ended_at) for row in tries]
    if rows:
        RenderRecord.objects.bulk_create(rows, batch_size=_BATCH, ignore_conflicts=True)


def record_exits(jobs, result, *, seconds=None, ended_at=None):
    """Record the running tries among ``jobs`` as ended; call it before their rows are written.

    Args:
        jobs: A ``Job`` queryset, or the pk of one job.
        result: The ``RecordResult``.
        seconds: The render time the worker reported with this end, if it did.
        ended_at: The manager's time of the end (now).
    """
    if not hasattr(jobs, 'filter'):
        jobs = Job.objects.filter(pk=jobs)
    try:
        with transaction.atomic():  # a savepoint: PostgreSQL refuses every statement after a failed one
            _write(jobs, result, seconds, ended_at or timezone.now())
    except Exception:
        if transaction.get_connection().needs_rollback:
            raise
        logger.exception("The render history misses a try that ended (%s).", result)


def lock_and_record_deleted(jobs):
    """For a delete with no locks of its own: lock ``jobs`` by pk, then record the running ones as canceled.

    Call it first in the delete's transaction.  Job rows come first in every lock order, so a claim or a result at
    the same moment is seen or waits.
    """
    take_write_lock(jobs)  # SQLite: a write transaction from the first statement
    list(lock_own_rows(jobs).order_by('pk').values_list('pk', flat=True))
    record_exits(jobs, RecordResult.CANCELED)
