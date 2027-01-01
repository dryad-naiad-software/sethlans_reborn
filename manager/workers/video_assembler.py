# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Video assembly engine for animations (video-output spec VO-ENC-1..3,
VO-ENC-8, VO-VID-9, VO-VID-10, VO-VID-12).

Runs ffmpeg in a background thread to assemble rendered frames into a
video file.  A concurrency semaphore (shared with the sequence builds)
limits the simultaneous ffmpeg runs.  The ffmpeg command builders and
runner are in :mod:`workers.video_ffmpeg`.

A build:

1. takes the animation's whole frame list, ``range(start_frame,
   end_frame + 1, frame_step)``; each frame needs a DONE row with a stored
   file that resolves under ``MEDIA_ROOT`` (``commonpath``) and is a
   regular file.  Any frame missing fails the build; nothing is skipped;
2. links each frame (hard link, else symbolic link, never a copy) as
   ``frame_<position, 6 digits><ext>`` into its own build folder under
   ``MEDIA_ROOT/.video-build/``, numbered from 1 in frame order, ``ext``
   from the animation's output format;
3. runs ffmpeg into ``out.<container>`` in that folder (no wall-clock
   limit; a stall watchdog);
4. renames the result to its storage name with ``os.replace`` (never read
   into memory) under ``animation_video_name`` (VO-VID-10:
   ``.../videos/<video id>/<slug>.<container>``, the same name on a
   retry) and records it; the build folder is removed in ``finally``.

Each build makes one ``AnimationVideo`` (VO-VID-9).  Every status write is
a short transaction that first locks the Animation row (``lock_parent``,
the VO-VID lock rule) and then updates the video row only while it is
still ASSEMBLING (``QuerySet.update()``, never ``save()``).  When the final
write changes no row (the video or its animation was deleted meanwhile),
the moved file is removed again, only while it is still this build's own
file, and an INFO line is logged.

A build waits for the parts check first, so a video due right after a
manager start is built once FFmpeg is found (#899), as sequence builds are
(#294); only then does a missing FFmpeg fail it.  A database error starts
the whole build again after a pause, a few times, then ends it in ERROR
(``video_retry``); that write is repeated until it succeeds, so no row stays
ASSEMBLING, which would refuse the delete of its animation, scene and project.

A run stopped with the manager (``FFmpegStopped``) is not a failure: the
row stays ASSEMBLING and the next start's reset marks it interrupted.  An
unexpected error stores only its class name; the details go to the log.
"""

import logging
import os
import threading

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import video_retry
from .constants import FORMAT_EXTENSIONS, RenderSettings, TilingConfiguration
from .constants_video import VideoStatus
from .models.upload_paths import animation_video_name
from .models.upload_paths_sequence import checked_path
from .parent_status import lock_parent
from .video_build_files import (
    StoreError, is_same_file, move_into_media, new_build_folder, remove_build_folder, remove_stored_video,
)
from .video_ffmpeg import FFmpegStopped, build_ffmpeg_command, run_ffmpeg, stopping
from .video_sequence_frames import FrameError, link_frame

logger = logging.getLogger(__name__)

NO_FFMPEG = "FFmpeg is not available on this system."

_max_concurrent = getattr(settings, 'SETHLANS_MAX_CONCURRENT_ASSEMBLIES', 2)
_assembly_semaphore = threading.Semaphore(_max_concurrent)


class VideoBuildError(Exception):
    """A build failed; the message is the manager's own text, safe to store."""


def _done_names(animation):
    """``{frame number: stored name}`` of the animation's DONE frames."""
    from .models import AnimationFrame, Job, JobStatus
    if animation.tiling_config != TilingConfiguration.NONE:
        rows = AnimationFrame.objects.filter(animation_id=animation.pk, status='DONE').values_list(
            'frame_number', 'output_file')
    else:
        rows = Job.objects.filter(animation_id=animation.pk, status=JobStatus.DONE).values_list(
            'start_frame', 'output_file')
    return dict(rows)


def frame_files(animation):
    """VO-VID-12: the absolute path of every frame of ``animation``, in frame order.

    Raises:
        VideoBuildError: a frame has no DONE row, no stored name, a path
            outside ``MEDIA_ROOT`` or no regular file.
    """
    from .models import Job
    storage = Job._meta.get_field('output_file').storage
    names = _done_names(animation)
    paths = []
    for number in range(animation.start_frame, animation.end_frame + 1, animation.frame_step):
        missing = VideoBuildError(f"Frame {number} has no rendered file; render it again, or create the animation "
                                  "again if its job was deleted.")
        if not names.get(number):
            raise missing
        try:
            path = checked_path(storage, names[number])
        except ValueError:
            raise VideoBuildError(f"Frame {number} is outside the media folder.") from None
        if not os.path.isfile(path):
            raise missing
        paths.append(path)
    return paths


def link_frames(paths, folder, extension):
    """VO-ENC-2: link ``paths`` as ``frame_000001<ext>`` ... into ``folder``; returns ffmpeg's pattern."""
    if '%' in folder:
        raise VideoBuildError("The media folder's path cannot be given to ffmpeg as a pattern.")
    try:
        for position, path in enumerate(paths, 1):
            link_frame(path, os.path.join(folder, f'frame_{position:06d}{extension}'))
    except FrameError as exc:
        raise VideoBuildError(str(exc)) from None
    return os.path.join(folder, f'frame_%06d{extension}')


def start_build(video_id):
    """Start the build thread of the video ``video_id``."""
    threading.Thread(
        target=assemble_animation_video, args=(video_id,), daemon=True, name=f'animation-video-{video_id}',
    ).start()


def schedule_build(video_id):
    """Start the build of ``video_id`` once the current transaction commits (``robust``, #225)."""
    transaction.on_commit(lambda: start_build(video_id), robust=True)


def assemble_animation_video(video_id):
    """
    Build the ``AnimationVideo`` ``video_id`` from its animation's frames.

    Runs in a background daemon thread.  It waits for the parts check, then
    builds the video and records the result, again after a database error.
    """
    from .services import parts_check

    parts_check.wait_for_checks(None)  # before the first read: no connection is held meanwhile
    message = video_retry.GAVE_UP
    for pause in (0, *video_retry.PAUSES):
        if pause:
            if stopping():
                return  # the next start marks it
            video_retry.wait(pause)
        try:
            message = _try_build(video_id)
            break
        except video_retry.DATABASE_ERRORS:
            logger.exception("The build of animation video %d hit a database error.", video_id)
        except Exception as exc:
            logger.exception("Error during the build of animation video %d.", video_id)
            message = f"The build failed ({type(exc).__name__})."
            break
    if message:
        _fail(video_id, message)


def _try_build(video_id):
    """One try of the build; returns the failure to record, or ``''``.

    Raises:
        DatabaseError, InterfaceError: nothing was recorded; the build may be tried again.
    """
    from .models import AnimationVideo
    from .services import parts_check

    video = AnimationVideo.objects.select_related('animation__project').filter(pk=video_id).first()
    if video is None:
        logger.error("Animation video %d not found for video assembly.", video_id)
        return ''
    if video.status != VideoStatus.ASSEMBLING:
        return ''  # its result is recorded: only the answer to the write was lost
    # Check ffmpeg availability via the parts-check (authoritative).
    if parts_check.get_status('ffmpeg').status != 'ready':
        return NO_FFMPEG
    with _assembly_semaphore:
        return _run_assembly(video)


def _assembling(video_id, animation_id):
    """VO-VID-9: lock the Animation row, then the video row's queryset while it is ASSEMBLING."""
    from .models import Animation, AnimationVideo
    lock_parent(Animation, animation_id)
    return AnimationVideo.objects.filter(pk=video_id, status=VideoStatus.ASSEMBLING)


def _record_failure(video_id, message):
    from .models import AnimationVideo
    animation_id = AnimationVideo.objects.filter(pk=video_id).values_list('animation_id', flat=True).first()
    if animation_id is None:
        return
    with transaction.atomic():
        _assembling(video_id, animation_id).update(status=VideoStatus.ERROR, error=message[:2000])


def _fail(video_id, message):
    """Record the failure (ASSEMBLING rows only), again after each database error until it is written (#899)."""
    pauses = iter(video_retry.PAUSES)
    while True:
        try:
            _record_failure(video_id, message)
            return
        except video_retry.DATABASE_ERRORS:
            logger.warning("Animation video %d could not be marked failed; trying again.", video_id, exc_info=True)
        if stopping():
            return  # the next start marks it
        video_retry.wait(next(pauses, video_retry.PAUSES[-1]))


def _build(video, folder):
    """Steps 1-3 in ``folder``; returns the path of the finished video."""
    animation = video.animation
    output_format = (animation.render_settings or {}).get(RenderSettings.IMAGE_FILE_FORMAT, 'PNG')
    if output_format not in FORMAT_EXTENSIONS:
        raise VideoBuildError(f"Unknown output format '{output_format}'.")
    pattern = link_frames(frame_files(animation), folder, FORMAT_EXTENSIONS[output_format])
    output_path = os.path.join(folder, f"out.{video.settings['container']}")
    try:
        cmd = build_ffmpeg_command(pattern, output_path, video.settings)
    except ValueError as exc:
        raise VideoBuildError(str(exc)) from None
    success, error_msg = run_ffmpeg(cmd, f"animation {animation.pk} video {video.pk}")
    if not success:
        raise VideoBuildError(error_msg)
    return output_path


def _store(video, output_path):
    """Step 4: move the video into storage under its VO-VID-10 name and record it."""
    name = animation_video_name(video.animation, video.pk, video.settings['container'])
    identity = move_into_media(output_path, name)
    with transaction.atomic():
        done = _assembling(video.pk, video.animation_id).update(
            file=name, status=VideoStatus.DONE, error='', completed_at=timezone.now())
    if not done:
        logger.info("Animation video %d is no longer assembling; removing its new file %s.", video.pk, name)
        if is_same_file(name, identity):
            remove_stored_video(name)
        return
    logger.info("Video %d of animation %d is built.", video.pk, video.animation_id)


def _run_assembly(video):
    """Core assembly logic, called while holding the semaphore; returns the failure to record, or ``''``."""
    folder_name = None
    try:
        folder_name, folder = new_build_folder()
        _store(video, _build(video, folder))
    except FFmpegStopped:
        logger.info("The build of animation video %d stopped with the manager; it stays ASSEMBLING.", video.pk)
    except (VideoBuildError, StoreError) as exc:
        logger.warning("The build of animation video %d failed: %s", video.pk, exc)
        return str(exc)
    finally:
        if folder_name is not None:
            remove_build_folder(folder_name)
    return ''
