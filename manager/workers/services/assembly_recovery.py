# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Image assemblies that did not finish (issue #225).

A ``TiledJob`` or ``AnimationFrame`` is claimed ``ASSEMBLING`` before its
tiles are stitched (``parent_status.py``); the stitching then runs in an
``on_commit`` callback.  If that callback raises, or the server stops
before it finishes, nothing else would ever move the row:

* :func:`run_assembly` wraps the callback and turns an escaping error into
  ``ERROR``;
* :func:`reset_interrupted_image_assemblies` does the same at server start
  for every row still ``ASSEMBLING``;
* :func:`retry_tiled_job` and :func:`retry_animation` claim such a failed
  row again (the ``retry-assembly/`` actions).  Only a successful assembly
  removes the tile files, so they are normally still there; when one is
  not, the retry is refused and a requeue renders it again (issue #642).

The stored reason starts with the assembly-failure prefix, so a later child
refresh does not claim the row by itself.

Lock order: AnimationFrame -> Animation, as everywhere (``parent_status.py``).
"""

import logging

from django.db import transaction
from django.utils import timezone

from ..models import Animation, AnimationFrame, AnimationFrameStatus, JobStatus, TiledJob, TiledJobStatus
from ..parent_dispatch import dispatch_tiled_animation
from ..parent_status import lock_parent, take_write_lock
from ..parent_status_rules import assembly_failure_reason, is_assembly_failure
from ..video_retry import DATABASE_ERRORS, repeat_at_start
from .lock_retry import run_with_lock_retry
from .row_locks import lock_own_rows
from .tile_check import (
    TILE_DELETED_ANIMATION, TILE_DELETED_JOB, find_gone_tiles, frames_lacking_tiles, lacks_tiles,
)

logger = logging.getLogger(__name__)

_WHAT = {TiledJob: 'Tile', AnimationFrame: 'Frame'}
STATUS = {TiledJob: TiledJobStatus, AnimationFrame: AnimationFrameStatus}
INTERRUPTED = 'Interrupted by a server restart.'


class RetryRefused(Exception):
    """No assembly failed, or a tile's image or row is missing (HTTP 409).

    An unreachable media folder answers 409 too, as ``tile_check.StorageAway``.
    """


def fail_assembly(model, pk, error):
    """CAS the row from ``ASSEMBLING`` to ``ERROR``; True when it was still claimed.

    A frame's animation is refreshed afterwards (``update()`` fires no signal).
    A SQLite lock error is retried (``lock_retry.py``).
    """
    status = STATUS[model]
    fields = {'status': status.ERROR, 'error_message': assembly_failure_reason(_WHAT[model], error)}
    if model is TiledJob:
        fields['completed_at'] = timezone.now()

    def _fail():
        with transaction.atomic(durable=True):
            take_write_lock(model.objects.filter(pk=pk))
            if not model.objects.filter(pk=pk, status=status.ASSEMBLING).update(**fields):
                return False
            if model is AnimationFrame:
                dispatch_tiled_animation(model.objects.values_list('animation_id', flat=True).get(pk=pk))
        return True

    return run_with_lock_retry(_fail, pk)


def run_assembly(assemble, model, pk):
    """Run ``assemble(pk)``; an error it lets through fails the row, then is raised (the callback logs it)."""
    try:
        assemble(pk)
    except Exception as exc:
        fail_assembly(model, pk, exc)
        raise


def reset_interrupted_image_assemblies():
    """Server start: every row still ``ASSEMBLING`` has no assembly behind it; returns how many were failed.

    Each row is failed on its own: one that cannot be written does not stop the others.
    What a database error left is tried again (#911).
    """
    failed = []
    try:
        repeat_at_start(lambda: _fail_interrupted(failed))
    except DATABASE_ERRORS as exc:
        # A database not migrated yet, or one that failed every try.
        logger.warning("Interrupted image assembly reset not finished: %s", exc)
    if failed:
        logger.info("Reset %d image assembly(ies) from ASSEMBLING to ERROR (server restart recovery).", len(failed))
    return len(failed)


def _fail_interrupted(failed):
    """Fail every row still ``ASSEMBLING``, adding it to ``failed``; the last database error is raised at the end."""
    rows = [
        (model, pk) for model, status in STATUS.items()
        for pk in model.objects.filter(status=status.ASSEMBLING).order_by('pk').values_list('pk', flat=True)
    ]
    error = None
    for model, pk in rows:
        try:
            if fail_assembly(model, pk, INTERRUPTED):
                failed.append((model, pk))
        except DATABASE_ERRORS as exc:
            logger.warning("Could not reset %s %s from ASSEMBLING.", model.__name__, pk, exc_info=True)
            error = exc
    if error is not None:
        raise error


def _tiles_ready(tiles, expected, gone):
    """Whether all ``expected`` tiles are DONE and still have their output file.

    ``gone`` (``find_gone_tiles``) are those whose file is not in the storage (issue #642).
    """
    there = tiles.filter(status=JobStatus.DONE).exclude(output_file='').exclude(
        output_file__isnull=True).values_list('pk', 'output_file')
    return sum(row not in gone for row in there) >= expected


def _claim_again(model, pk, assemble):
    model.objects.filter(pk=pk).update(
        status=STATUS[model].ASSEMBLING, error_message='',
        **({'completed_at': None} if model is TiledJob else {}),
    )
    transaction.on_commit(lambda: run_assembly(assemble, model, pk), robust=True)


def retry_tiled_job(pk):
    """Run a TiledJob's failed assembly again; returns 1.

    The assembly runs on commit, so under autocommit it has finished when this
    returns; the count says how many runs were claimed, not how they ended.

    Raises:
        RetryRefused: its assembly did not fail, or a tile is gone.
        StorageAway: a tile file looks gone and the media folder is not there.
    """
    from ..image_assembler import assemble_tiled_job_image

    gone = find_gone_tiles(TiledJob, pk)  # the files are looked at before anything is locked
    with transaction.atomic():
        parent = lock_parent(TiledJob, pk)
        if parent is None or parent.status != TiledJobStatus.ERROR or not is_assembly_failure(parent.error_message):
            raise RetryRefused("The assembly of this tiled job has not failed.")
        if lacks_tiles(parent):
            raise RetryRefused(TILE_DELETED_JOB)
        if not _tiles_ready(parent.jobs.all(), parent.tile_count_x * parent.tile_count_y, gone):
            raise RetryRefused("A tile image is missing; requeue the job to render it again.")
        _claim_again(TiledJob, pk, assemble_tiled_job_image)
    return 1


def retry_animation(animation_id):
    """Run the failed frame assemblies of an animation again; returns how many frames.

    As :func:`retry_tiled_job`: the runs have finished on return, however they ended.

    Raises:
        RetryRefused: no frame has a failed assembly whose tiles are all there.
        StorageAway: a tile file looks gone and the media folder is not there.
    """
    from ..image_assembler import assemble_animation_frame_image

    gone = find_gone_tiles(Animation, animation_id)  # the files are looked at before anything is locked
    with transaction.atomic():
        frames = AnimationFrame.objects.filter(animation_id=animation_id)
        take_write_lock(frames)
        failed = [
            frame for frame in lock_own_rows(frames.filter(status=AnimationFrameStatus.ERROR)).order_by('pk')
            if is_assembly_failure(frame.error_message)
        ]
        if not failed:
            raise RetryRefused("No frame assembly of this animation has failed.")
        animation = Animation.objects.get(pk=animation_id)
        tile_x, tile_y = animation.get_tile_counts()
        broken = frames_lacking_tiles(animation)
        whole = [frame for frame in failed if frame.pk not in broken]
        if not whole:
            raise RetryRefused(TILE_DELETED_ANIMATION)
        ready = [frame.pk for frame in whole if _tiles_ready(frame.tile_jobs.all(), tile_x * tile_y, gone)]
        if not ready:
            raise RetryRefused("A tile image is missing; requeue the animation to render it again.")
        for frame_pk in ready:
            _claim_again(AnimationFrame, frame_pk, assemble_animation_frame_image)
        dispatch_tiled_animation(animation_id)  # out of ERROR while its frames assemble
    return len(ready)
