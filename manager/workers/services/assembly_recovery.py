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
  row again (the ``retry-assembly/`` actions).  The tile files are only
  removed after a successful assembly, so they are still there.

The stored reason starts with the assembly-failure prefix, so a later child
refresh does not claim the row by itself.

Lock order: AnimationFrame -> Animation, as everywhere (``parent_status.py``).
"""

import logging

from django.db import DatabaseError, OperationalError, ProgrammingError, transaction
from django.utils import timezone

from ..models import Animation, AnimationFrame, AnimationFrameStatus, JobStatus, TiledJob, TiledJobStatus
from ..parent_dispatch import dispatch_tiled_animation
from ..parent_status import lock_parent, take_write_lock
from ..parent_status_rules import assembly_failure_reason, is_assembly_failure
from .lock_retry import run_with_lock_retry
from .row_locks import lock_own_rows

logger = logging.getLogger(__name__)

_WHAT = {TiledJob: 'Tile', AnimationFrame: 'Frame'}
STATUS = {TiledJob: TiledJobStatus, AnimationFrame: AnimationFrameStatus}
INTERRUPTED = 'Interrupted by a server restart.'


class RetryRefused(Exception):
    """There is no failed assembly to run again (HTTP 409)."""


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
    """
    count = 0
    try:
        rows = [
            (model, pk) for model, status in STATUS.items()
            for pk in model.objects.filter(status=status.ASSEMBLING).order_by('pk').values_list('pk', flat=True)
        ]
    except (OperationalError, ProgrammingError) as exc:
        # Usually a database not migrated yet.
        logger.warning("Interrupted image assembly reset skipped: %s", exc)
        return 0
    for model, pk in rows:
        try:
            count += fail_assembly(model, pk, INTERRUPTED)
        except DatabaseError:
            logger.warning("Could not reset %s %s from ASSEMBLING.", model.__name__, pk, exc_info=True)
    if count:
        logger.info("Reset %d image assembly(ies) from ASSEMBLING to ERROR (server restart recovery).", count)
    return count


def _tiles_ready(tiles, expected):
    """Whether all ``expected`` tiles are DONE and still have their output file."""
    return tiles.filter(status=JobStatus.DONE).exclude(output_file='').exclude(
        output_file__isnull=True).count() >= expected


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
    """
    from ..image_assembler import assemble_tiled_job_image

    with transaction.atomic():
        parent = lock_parent(TiledJob, pk)
        if parent is None or parent.status != TiledJobStatus.ERROR or not is_assembly_failure(parent.error_message):
            raise RetryRefused("The assembly of this tiled job has not failed.")
        if not _tiles_ready(parent.jobs.all(), parent.tile_count_x * parent.tile_count_y):
            raise RetryRefused("Not every tile is rendered; requeue the job instead.")
        _claim_again(TiledJob, pk, assemble_tiled_job_image)
    return 1


def retry_animation(animation_id):
    """Run the failed frame assemblies of an animation again; returns how many frames.

    As :func:`retry_tiled_job`: the runs have finished on return, however they ended.

    Raises:
        RetryRefused: no frame has a failed assembly whose tiles are all there.
    """
    from ..image_assembler import assemble_animation_frame_image

    with transaction.atomic():
        frames = AnimationFrame.objects.filter(animation_id=animation_id)
        take_write_lock(frames)
        failed = [
            frame for frame in lock_own_rows(frames.filter(status=AnimationFrameStatus.ERROR)).order_by('pk')
            if is_assembly_failure(frame.error_message)
        ]
        if not failed:
            raise RetryRefused("No frame assembly of this animation has failed.")
        ready = []
        tile_x, tile_y = Animation.objects.get(pk=animation_id).get_tile_counts()
        for frame in failed:
            if _tiles_ready(frame.tile_jobs.all(), tile_x * tile_y):
                ready.append(frame.pk)
        if not ready:
            raise RetryRefused("Not every tile is rendered; requeue the animation instead.")
        for frame_pk in ready:
            _claim_again(AnimationFrame, frame_pk, assemble_animation_frame_image)
        dispatch_tiled_animation(animation_id)  # out of ERROR while its frames assemble
    return len(ready)
