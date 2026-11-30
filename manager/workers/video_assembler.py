# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Video assembly engine for animations (video-output spec VO-ENC-1..3,
VO-ENC-8, VO-VID-12).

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
   into memory) and records it with ``update()`` under the Animation row
   lock; the build folder is removed in ``finally``.  Until each video has
   its own record (chunk 4), the storage name carries the build folder's
   hex (``<slug>-<hex>.<container>`` in the ``animation_video_upload_path``
   folder), so a build never overwrites a file a DONE row points to; the
   previous file is removed only after the row update commits.  A row no
   longer ASSEMBLING loses only this build's own file.

A run stopped with the manager (``FFmpegStopped``) is not a failure: the
row stays ASSEMBLING and the next start's reset marks it interrupted.  An
unexpected error stores only its class name; the details go to the log.

All database writes are ``QuerySet.update()`` (no ``post_save``).
"""

import logging
import os
import threading

from django.conf import settings
from django.db import transaction
from django.utils.text import slugify

from .constants import FORMAT_EXTENSIONS, RenderSettings, TilingConfiguration
from .constants_video import VideoStatus
from .models.upload_paths import animation_video_upload_path
from .models.upload_paths_sequence import checked_path
from .parent_status import lock_parent
from .services import media_remove
from .video_build_files import StoreError, move_into_media, new_build_folder, remove_build_folder
from .video_ffmpeg import FFmpegStopped, build_ffmpeg_command, run_ffmpeg
from .video_sequence_frames import FrameError, link_frame

logger = logging.getLogger(__name__)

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
        missing = VideoBuildError(f"Frame {number} has no rendered file; render it again.")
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


def assemble_animation_video(animation_id):
    """
    Assemble rendered frames into a video file using ffmpeg.

    This function is intended to run in a background daemon thread.
    It acquires the concurrency semaphore, builds the video and records
    the result.

    Args:
        animation_id: Primary key of the Animation to assemble.
    """
    from .models import Animation
    from .services import parts_check

    try:
        animation = Animation.objects.select_related('project').get(pk=animation_id)
    except Animation.DoesNotExist:
        logger.error("Animation %d not found for video assembly.", animation_id)
        return

    # Check ffmpeg availability via the parts-check (authoritative).
    if parts_check.get_status('ffmpeg').status != 'ready':
        _fail(animation_id, 'FFmpeg is not available on this system.')
        return

    try:
        with _assembly_semaphore:
            _run_assembly(animation)
    except Exception:
        logger.exception("Unexpected error in video assembly for animation %d.", animation_id)


def _fail(animation_id, message):
    from .models import Animation
    Animation.objects.filter(pk=animation_id).update(video_status=VideoStatus.ERROR, video_error=message[:2000])


def _build(animation, folder):
    """Steps 1-3 in ``folder``; returns the path of the finished video."""
    output_format = (animation.render_settings or {}).get(RenderSettings.IMAGE_FILE_FORMAT, 'PNG')
    if output_format not in FORMAT_EXTENSIONS:
        raise VideoBuildError(f"Unknown output format '{output_format}'.")
    pattern = link_frames(frame_files(animation), folder, FORMAT_EXTENSIONS[output_format])
    output_path = os.path.join(folder, f"out.{animation.video_settings['container']}")
    try:
        cmd = build_ffmpeg_command(pattern, output_path, animation.video_settings)
    except ValueError as exc:
        raise VideoBuildError(str(exc)) from None
    success, error_msg = run_ffmpeg(cmd, f"animation {animation.pk}")
    if not success:
        raise VideoBuildError(error_msg)
    return output_path


def _remove(name):
    try:
        media_remove.remove_file(name)
    except ValueError as exc:
        logger.warning("Could not remove %s: %s", name, exc)


def _store(animation, output_path, build_name):
    """Step 4: move the video into storage under a name of its own and record it."""
    from .models import Animation
    container = animation.video_settings['container']
    name = animation_video_upload_path(animation, f"{slugify(animation.name) or 'animation'}-{build_name}.{container}")
    move_into_media(output_path, name)
    with transaction.atomic():
        lock_parent(Animation, animation.pk)
        mine = Animation.objects.filter(pk=animation.pk, video_status=VideoStatus.ASSEMBLING)
        old = mine.values_list('video_file', flat=True).first()
        done = mine.update(video_file=name, video_status=VideoStatus.DONE, video_error='')
        if done and old and old != name:
            transaction.on_commit(lambda: _remove(old), robust=True)
    if not done:
        logger.info("Animation %d is no longer assembling its video; removing the new file %s.", animation.pk, name)
        _remove(name)
        return
    logger.info("Video assembly complete for animation %d.", animation.pk)


def _run_assembly(animation):
    """Core assembly logic, called while holding the semaphore."""
    folder_name = None
    try:
        folder_name, folder = new_build_folder()
        _store(animation, _build(animation, folder), folder_name)
    except FFmpegStopped:
        logger.info("Video assembly for animation %d stopped with the manager; it stays ASSEMBLING.", animation.pk)
    except (VideoBuildError, StoreError) as exc:
        logger.warning("Video assembly for animation %d failed: %s", animation.pk, exc)
        _fail(animation.pk, str(exc))
    except Exception as exc:
        logger.exception("Error during video assembly for animation %d.", animation.pk)
        _fail(animation.pk, f"The build failed ({type(exc).__name__}).")
    finally:
        if folder_name is not None:
            remove_build_folder(folder_name)
