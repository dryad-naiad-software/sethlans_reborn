# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Refresh a parent's status and run what the refresh asks for (issue #219).

The ``refresh_*`` functions in ``parent_status.py`` return True when the
caller must act: schedule tile assembly (TiledJob / AnimationFrame) or
trigger video assembly (Animation).  Every caller (the ``post_save``
handlers, cascade requeue, project cancel-all) goes through these
``dispatch_*`` functions so no True return is dropped.

Image assembly is deferred with ``transaction.on_commit``: it deletes the
tile files, so it must only run once the ASSEMBLING claim and the child
writes that led to it are committed.  Under autocommit (no outer
transaction) the callback runs immediately.  The callbacks are
``robust``: an assembly error is logged by Django instead of escaping
into a caller whose write has already committed, and it does not drop
the callbacks queued after it (the video thread start too, #225).  A
parent whose assembly raises is failed rather than left ASSEMBLING
(``services/assembly_recovery.py``).
"""

import logging

from django.db import transaction

from .constants import TilingConfiguration, UnrealKind
from .constants_video import VideoStatus
from .models import Animation, AnimationFrame, AnimationFrameStatus, AnimationVideo, JobStatus, TiledJob
from .parent_status import (
    lock_parent,
    refresh_animation_frame,
    refresh_tiled_animation,
    refresh_tiled_job,
    refresh_untiled_animation,
)

logger = logging.getLogger(__name__)


def _trigger_video_assembly(animation_id):
    """
    VO-VID-4: claim the animation's ``PENDING`` video once it is DONE.

    Only the video made at animation create can be ``PENDING`` (a video
    made later or retried starts ``ASSEMBLING``).  In one transaction the
    Animation row is locked first (``lock_parent``, the VO-VID lock rule),
    then that video is claimed with a compare-and-set
    ``filter(pk=..., status=PENDING).update(status=ASSEMBLING)``; only a
    claim that changed a row starts the build thread, on commit
    (``robust``, #225).  An animation without a ``PENDING`` video, or no
    longer DONE under the lock, starts nothing.

    NOTE: this handler MUST NOT call ``instance.save()``: it is a recurring footgun.
    """
    from .video_assembler import schedule_build

    with transaction.atomic():
        animation = lock_parent(Animation, animation_id)
        if animation is None or animation.status != JobStatus.DONE:
            return
        pending = AnimationVideo.objects.filter(
            animation_id=animation_id, status=VideoStatus.PENDING,
        ).values_list('pk', flat=True).first()
        if pending is None:
            return
        claimed = AnimationVideo.objects.filter(pk=pending, status=VideoStatus.PENDING).update(
            status=VideoStatus.ASSEMBLING,
        )
        if claimed == 1:
            schedule_build(pending)


def dispatch_tiled_job(tiled_job_id):
    """Refresh a TiledJob; schedule assembly when it was claimed."""
    from .image_assembler import assemble_tiled_job_image
    from .services.assembly_recovery import run_assembly

    if refresh_tiled_job(tiled_job_id):
        logger.info(f"All tiles for TiledJob {tiled_job_id} are complete. Scheduling assembly.")
        transaction.on_commit(
            lambda pk=tiled_job_id: run_assembly(assemble_tiled_job_image, TiledJob, pk), robust=True,
        )


def dispatch_untiled_animation(animation_id):
    """Refresh a non-tiled Animation; trigger video when it is DONE."""
    if refresh_untiled_animation(animation_id):
        _trigger_video_assembly(animation_id)


def dispatch_tiled_animation(animation_id):
    """Refresh a tiled Animation from its frames; video when DONE."""
    if refresh_tiled_animation(animation_id):
        logger.info(f"All frames for Animation {animation_id} are complete.")
        _trigger_video_assembly(animation_id)


def dispatch_frame_only(frame_id):
    """Refresh one frame; schedule its assembly when claimed.

    Returns True when assembly was scheduled (the assembler's
    ``frame.save()`` calls then update the animation).
    """
    from .image_assembler import assemble_animation_frame_image
    from .services.assembly_recovery import run_assembly

    if not refresh_animation_frame(frame_id):
        return False
    logger.info(f"All tiles for AnimationFrame {frame_id} are complete. Scheduling assembly.")
    transaction.on_commit(
        lambda pk=frame_id: run_assembly(assemble_animation_frame_image, AnimationFrame, pk), robust=True,
    )
    return True


def dispatch_animation_frame(frame_id):
    """Refresh a frame, then its animation unless assembly was scheduled."""
    if dispatch_frame_only(frame_id):
        return
    animation_id = AnimationFrame.objects.filter(
        pk=frame_id,
    ).values_list('animation_id', flat=True).first()
    if animation_id is not None:
        dispatch_tiled_animation(animation_id)


def dispatch_for_job(job, update_fields=None):
    """Recompute the parent of a saved child ``Job`` (a ``shots`` job's discovery, a piece's submission).

    ``update_fields`` is the save's: a piece's submission is refreshed only
    for a full save or one that writes ``status`` (not a progress PATCH).
    """
    if job.animation_frame_id:
        dispatch_animation_frame(job.animation_frame_id)
    elif job.animation_id:
        if job.animation.tiling_config == TilingConfiguration.NONE:
            dispatch_untiled_animation(job.animation_id)
    elif job.tiled_job_id:
        dispatch_tiled_job(job.tiled_job_id)
    elif job.unreal_kind == UnrealKind.SHOTS:
        # Sequence FR-SD-9: imported here, the service imports the renderers.
        from .services.sequence_discovery import on_shots_job_saved
        on_shots_job_saved(job)
    elif job.sequence_submission_id and (update_fields is None or 'status' in update_fields):
        # Sequence FR-SS-3: the shots the piece covers, then the submission.
        from .services.sequence_status import refresh_for_job
        refresh_for_job(job)


def dispatch_animation(animation_id):
    """Refresh a whole animation, every unfinished frame included.

    Used after cascade requeue, whose ``QuerySet.update()`` bypasses
    ``post_save``.  Frames are refreshed in pk order (stable lock order),
    then the animation once.
    """
    animation = Animation.objects.filter(pk=animation_id).first()
    if animation is None:
        return
    if animation.tiling_config == TilingConfiguration.NONE:
        dispatch_untiled_animation(animation_id)
        return
    frame_ids = animation.frames.exclude(
        status__in=[AnimationFrameStatus.DONE, AnimationFrameStatus.ASSEMBLING],
    ).order_by('pk').values_list('pk', flat=True)
    for frame_id in list(frame_ids):
        dispatch_frame_only(frame_id)
    dispatch_tiled_animation(animation_id)


def dispatch_parents(rows):
    """Refresh the parents of a batch of child jobs.

    Args:
        rows: iterable of ``(tiled_job_id, animation_id, animation_frame_id
            [, sequence_submission_id])`` for the child jobs that changed
            (e.g. a bulk cancel).

    Each parent is refreshed once, in sorted order: tiled jobs, then
    frames, then animations (frame before animation, as everywhere), then
    sequence submissions, every shot (sequence FR-SS-8; the caller holds
    the Job rows, so the order is Job -> SequenceSubmission).
    """
    rows = [(tuple(row) + (None,))[:4] for row in rows]
    tiled_ids = sorted({t for t, _a, _f, _s in rows if t})
    frame_ids = sorted({f for _t, _a, f, _s in rows if f})
    animation_ids = sorted({a for _t, a, _f, _s in rows if a})
    submission_ids = sorted({s for _t, _a, _f, s in rows if s})
    for pk in tiled_ids:
        dispatch_tiled_job(pk)
    for pk in frame_ids:
        dispatch_frame_only(pk)
    for pk in animation_ids:
        dispatch_animation_status(pk)
    if submission_ids:
        from .services.sequence_status import refresh_submission
        for pk in submission_ids:
            refresh_submission(pk)


def dispatch_animation_status(animation_id):
    """Refresh an animation's own status (frames are not refreshed)."""
    tiling = Animation.objects.filter(pk=animation_id).values_list(
        'tiling_config', flat=True,
    ).first()
    if tiling == TilingConfiguration.NONE:
        dispatch_untiled_animation(animation_id)
    elif tiling is not None:
        dispatch_tiled_animation(animation_id)
