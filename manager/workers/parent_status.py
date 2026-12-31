# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Recompute TiledJob / Animation / AnimationFrame status from children.

Issue #219.  The decision rules live in ``parent_status_rules.py``, the
counting of the children in ``parent_summary.py``; this module applies the
rules to the database.  Callers go through
``parent_dispatch.py``, which also runs whatever a ``True`` return asks
for (assembly, video assembly).

Locking (``lock_parent``): each refresh runs in ``transaction.atomic`` and
its FIRST statement is a write, a zero-row ``UPDATE`` of the parent row.
On SQLite that makes the deferred transaction take the write lock before
it reads anything, so a concurrent writer makes it wait on
``busy_timeout``; reading first and writing later fails at once with
SQLITE_BUSY_SNAPSHOT ("database is locked") when another connection
commits in between.  It then takes ``SELECT ... FOR UPDATE`` on the parent
row only (no ``select_related`` join) for PostgreSQL/MySQL.  Two children
finishing together therefore serialise on the parent row, and the second
refresh always counts the first one's write.

Lock order: Job (child) -> AnimationFrame -> Animation, and tile Job ->
TiledJob, the same order the job-mutation views use.

Writes are ``QuerySet.update()`` (no ``post_save`` recursion), skipped
when nothing changed, and the ASSEMBLING claim is a compare-and-set on
the status that was read.
"""

import logging

from django.db import transaction
from django.utils import timezone

from .job_cap import frame_count
from .models import (
    Animation, AnimationFrame, AnimationFrameStatus,
    JobStatus, TiledJob, TiledJobStatus,
)
from .parent_canceled import stays_canceled
from .parent_status_rules import (
    COMPLETE, FAILED, FRAMES_DELETED, TILE_DELETED_ANIMATION, TILE_DELETED_JOB,
    assembly_failure_reason, failure_reason, is_assembly_failure, next_parent_state, tiles_deleted,
)
from .parent_summary import first_failed_frame, first_failed_job, summarize_frames, summarize_jobs

logger = logging.getLogger(__name__)

# A status value no row ever has; see ``take_write_lock``.
_LOCK_SENTINEL = '__write_lock__'


def take_write_lock(queryset, field='status'):
    """Run a zero-row UPDATE so SQLite takes its write lock now.

    Matches no row on any backend (``field`` never equals the sentinel;
    models without ``status``, such as ``Project``, name another text
    column), so it changes nothing; it only makes the current transaction
    a write transaction from its first statement.
    """
    queryset.filter(**{field: _LOCK_SENTINEL}).update(**{field: _LOCK_SENTINEL})


def lock_parent(model, pk):
    """Write-lock and return the parent row (``None`` if it is gone)."""
    take_write_lock(model.objects.filter(pk=pk))
    return model.objects.select_for_update().filter(pk=pk).first()


def _write(parent, fields):
    """Update only the fields whose value differs from *parent*'s."""
    changed = {
        name: value for name, value in fields.items()
        if getattr(parent, name) != value
    }
    if changed:
        type(parent).objects.filter(pk=parent.pk).update(**changed)
    return changed


def _claim_assembly(parent, assembling_status, **extra):
    """CAS the parent into ASSEMBLING; True only if this call won.

    An ERROR parent whose reason is an assembly failure is never claimed
    again (every child is DONE, so a refresh would loop into assembly).
    """
    if parent.status == JobStatus.ERROR and is_assembly_failure(parent.error_message):
        return False
    claimed = type(parent).objects.filter(
        pk=parent.pk, status=parent.status,
    ).update(status=assembling_status, error_message='', **extra)
    return claimed == 1


def _settle(parent, state, summary, noun, first_failure, **fields):
    """Write the FAILED / active outcome for a TiledJob or Animation."""
    if state == FAILED:
        fields.update(
            status=JobStatus.ERROR,
            error_message=failure_reason(summary, noun, first_failure()),
            completed_at=parent.completed_at or timezone.now(),
        )
    else:
        fields.update(status=state, error_message='', completed_at=None)
    if _write(parent, fields).get('status') == JobStatus.ERROR:
        logger.warning(
            "%s %s set to ERROR: %s", type(parent).__name__, parent.pk,
            fields['error_message'],
        )


def _fail_deleted(parent, reason, **fields):
    """ERROR for a parent whose pieces were deleted (#862); a failed assembly keeps its own reason (#642)."""
    if not is_assembly_failure(parent.error_message):
        _write(parent, dict(fields, status=JobStatus.ERROR, error_message=reason))


def _complete_animation(parent, render_time):
    _write(parent, {
        'status': JobStatus.DONE,
        'error_message': '',
        'total_render_time_seconds': render_time,
        'completed_at': parent.completed_at or timezone.now(),
    })


def refresh_tiled_job(tiled_job_id):
    """Recompute a TiledJob's status from its tile jobs.

    Returns:
        True when every tile is DONE and this call claimed assembly (the
        parent was moved to ASSEMBLING); the caller must then schedule
        ``assemble_tiled_job_image``.  False otherwise.
    """
    with transaction.atomic():
        parent = lock_parent(TiledJob, tiled_job_id)
        if parent is None or parent.status in (
            TiledJobStatus.ASSEMBLING, TiledJobStatus.DONE,
        ) or stays_canceled(parent):
            return False
        tiles = parent.jobs.all()
        summary = summarize_jobs(tiles)
        expected = parent.tile_count_x * parent.tile_count_y
        if tiles_deleted(summary, expected):
            _fail_deleted(
                parent, assembly_failure_reason('Tile', TILE_DELETED_JOB),
                total_render_time_seconds=summary.render_time, completed_at=parent.completed_at or timezone.now(),
            )
            return False
        state = next_parent_state(summary, expected, parent.status)
        if state == COMPLETE:
            return _claim_assembly(
                parent, TiledJobStatus.ASSEMBLING,
                total_render_time_seconds=summary.render_time,
            )
        _settle(
            parent, state, summary, 'tiles', lambda: first_failed_job(tiles),
            total_render_time_seconds=summary.render_time,
        )
    return False


def refresh_untiled_animation(animation_id):
    """Recompute a non-tiled Animation's status from its frame jobs.

    Returns:
        True when every frame job is DONE (animation is DONE); the caller
        then triggers video assembly (an idempotent CAS).
    """
    with transaction.atomic():
        parent = lock_parent(Animation, animation_id)
        if parent is None or stays_canceled(parent):
            return False
        jobs = parent.jobs.all()
        summary = summarize_jobs(jobs)
        if summary.total == 0:
            if parent.status != JobStatus.DONE:  # a finished animation stays finished
                _fail_deleted(parent, FRAMES_DELETED, completed_at=parent.completed_at or timezone.now())
            return False
        state = next_parent_state(summary, summary.total, parent.status)
        if state == COMPLETE:
            _complete_animation(parent, summary.render_time)
            return True
        _settle(
            parent, state, summary, 'frames', lambda: first_failed_job(jobs),
            total_render_time_seconds=summary.render_time,
        )
    return False


def refresh_animation_frame(frame_id):
    """Recompute a tiled-animation frame's status from its tile jobs.

    Returns:
        True when every tile is DONE and this call claimed assembly (the
        frame was moved to ASSEMBLING); the caller must then schedule
        ``assemble_animation_frame_image``.  False otherwise.
    """
    with transaction.atomic():
        frame = lock_parent(AnimationFrame, frame_id)
        if frame is None or frame.status in (
            AnimationFrameStatus.ASSEMBLING, AnimationFrameStatus.DONE,
        ):
            return False
        tiles = frame.tile_jobs.all()
        summary = summarize_jobs(tiles)
        tile_x, tile_y = frame.animation.get_tile_counts()  # lazy, unlocked
        if tiles_deleted(summary, tile_x * tile_y):
            _fail_deleted(frame, assembly_failure_reason('Frame', TILE_DELETED_ANIMATION))
            return False
        state = next_parent_state(summary, tile_x * tile_y, frame.status)
        if state == COMPLETE:
            return _claim_assembly(frame, AnimationFrameStatus.ASSEMBLING)
        if state == FAILED:
            _write(frame, {
                'status': AnimationFrameStatus.ERROR,
                'error_message': failure_reason(
                    summary, 'tiles', first_failed_job(tiles),
                ),
            })
        elif frame.status == AnimationFrameStatus.ERROR:
            _write(frame, {'status': AnimationFrameStatus.PENDING, 'error_message': ''})
    return False


def refresh_tiled_animation(animation_id):
    """Recompute a tiled Animation's status from its AnimationFrames.

    Returns:
        True when every expected frame is DONE (animation is DONE); the
        caller then triggers video assembly (an idempotent CAS).
    """
    with transaction.atomic():
        parent = lock_parent(Animation, animation_id)
        if parent is None or stays_canceled(parent):
            return False
        expected = frame_count(parent.start_frame, parent.end_frame, parent.frame_step)
        summary = summarize_frames(parent)
        state = next_parent_state(summary, expected, parent.status)
        if state == COMPLETE:
            _complete_animation(parent, summary.render_time)
            return True
        _settle(
            parent, state, summary, 'frames',
            lambda: first_failed_frame(parent),
            total_render_time_seconds=summary.render_time,
        )
    return False
