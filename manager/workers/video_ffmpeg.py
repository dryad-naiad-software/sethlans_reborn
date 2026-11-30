# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
ffmpeg command builders and runner for video assembly.

Every command is an argument list whose first element is the
parts-check resolved ffmpeg path; it is run with ``shell=False`` and
never string-formatted. Settings are checked against the hardcoded
allowlists of :mod:`workers.constants_video` before use.

A frame rate is an integer (Blender animations) or a ``(num, den)``
fraction (Unreal sequences, D19).  Sequence videos (D13, FR-SV-3..6) add
a ``-video_track_timescale`` that is a multiple of ``num`` for MP4 and MOV,
and the same ``-movie_timescale``, so every frame and every edit list lasts
a whole number of ticks and shot videos join by stream copy; the concat
list is written by :func:`concat_list_text` and its command always pairs
``-safe 0`` with ``-protocol_whitelist file``.

Every encode, concat and mux carries ``-nostdin -progress pipe:1 -nostats``
for the stall watchdog of the runner (:mod:`workers.video_ffmpeg_run`,
re-exported here); the ``framecrc`` probe never does, its stdout is the
packet list.
"""

import math
import os

from .constants_video import (
    TIMESCALE_CONTAINERS, TRACK_TIMESCALE_BASE, VIDEO_AUDIO_CODECS, VIDEO_CODECS, VIDEO_CONTAINERS,
)
# The runner lives in its own module; these names stay importable from here.
from .video_ffmpeg_run import (  # noqa: F401 -- re-exported
    STALL_MESSAGE, STALL_SECONDS, STDERR_KEEP, FFmpegStopped, run_ffmpeg, run_ffmpeg_output, stop_all, stopping,
)

RATE_NUM_MAX, RATE_DEN_MAX = 1_000_000, 1_001
# Before the inputs of every encode, concat and mux (VO-ENC-4): no stdin,
# progress as ``key=value`` lines on stdout for the watchdog, no stats on stderr.
PROGRESS_ARGS = ('-nostdin', '-progress', 'pipe:1', '-nostats')
# VO-ENC-8: 4:2:0 codecs need an even width and height; an odd one loses its last column or row.
YUV420_CODECS = frozenset({'libx264', 'libx265', 'libvpx-vp9'})
CROP_TO_EVEN = 'crop=trunc(iw/2)*2:trunc(ih/2)*2'


def resolve_ffmpeg_executable():
    """Return parts-check resolved FFmpeg path (fallback ``'ffmpeg'``)."""
    from .services import parts_check
    return parts_check.get_status('ffmpeg').path or 'ffmpeg'


def rate_text(framerate):
    """``'24'`` for an int 1-120, ``'30000/1001'`` for a ``(num, den)`` of at most 120 fps.

    Raises ``ValueError`` for anything else.
    """
    if isinstance(framerate, int) and not isinstance(framerate, bool):
        if 1 <= framerate <= 120:
            return str(framerate)
    elif isinstance(framerate, (list, tuple)) and len(framerate) == 2 and all(
            isinstance(v, int) and not isinstance(v, bool) for v in framerate):
        num, den = framerate
        if 1 <= num <= RATE_NUM_MAX and 1 <= den <= RATE_DEN_MAX and den <= num <= 120 * den:
            return f'{num}/{den}'
    raise ValueError(f"Invalid framerate '{framerate}'. Must be int 1-120 or (num, den) up to 120 fps.")


def _checked(video_settings):
    """``(codec, container, crf)`` checked against the allowlists."""
    codec = video_settings.get('codec')
    container = video_settings.get('container')
    crf = video_settings.get('crf')
    if codec not in VIDEO_CODECS:
        raise ValueError(f"Invalid codec '{codec}'. Allowed: {sorted(VIDEO_CODECS)}")
    if container not in VIDEO_CONTAINERS:
        raise ValueError(f"Invalid container '{container}'. Allowed: {sorted(VIDEO_CONTAINERS)}")
    if not isinstance(crf, int) or not (0 <= crf <= 51):
        raise ValueError(f"Invalid crf '{crf}'. Must be int 0-51.")
    return codec, container, crf


def _codec_args(codec, crf, container=None):
    if codec == 'libx265' and container == 'mp4':
        # H.265 in MP4: the hvc1 tag that QuickTime, Resolve and browsers expect.
        return ['-pix_fmt', 'yuv420p', '-crf', str(crf), '-tag:v', 'hvc1']
    if codec == 'prores_ks':
        # ProRes: use HQ profile, no CRF, different pixel format
        return ['-profile:v', '3', '-pix_fmt', 'yuva444p10le']
    if codec == 'libvpx-vp9':
        # VP9: requires -b:v 0 for CRF mode
        return ['-pix_fmt', 'yuv420p', '-b:v', '0', '-crf', str(crf)]
    # H.264 / H.265
    return ['-pix_fmt', 'yuv420p', '-crf', str(crf)]


def track_timescale(rate):
    """D13: the smallest multiple of ``num`` of at least 90000; a frame then lasts exactly ``k * den`` ticks."""
    num = rate[0] if isinstance(rate, (list, tuple)) else int(rate)
    return math.ceil(TRACK_TIMESCALE_BASE / num) * num


def timescale_args(container, rate):
    """D13: ``-video_track_timescale`` and ``-movie_timescale`` (:func:`track_timescale`) for MP4 and MOV.

    The movie timescale also carries the edit list's duration; left at the
    muxer's default (1000) a B-frame video's length is written in whole
    milliseconds, so a shot of 212 frames at 24 fps can read 30 ticks short
    and the concat demuxer overlaps the next shot by that much (#291).
    Nothing for WebM.
    """
    if container not in TIMESCALE_CONTAINERS:
        return []
    ticks = str(track_timescale(rate))
    return ['-video_track_timescale', ticks, '-movie_timescale', ticks]


def build_ffmpeg_command(frame_pattern, output_path, video_settings):
    """
    Build the ffmpeg argument list of an animation video from video_settings.

    The frames are ``frame_pattern`` numbered from 1 (VO-ENC-2); the rate
    goes to the image2 input as ``-framerate`` (an int or ``num/den``,
    VO-RATE-3); 4:2:0 codecs crop an odd size to even (VO-ENC-8).

    First argv element is the parts-check resolved path (single argv
    element — never string-formatted, never wrapped in a shell).
    Performs defense-in-depth validation against hardcoded allowlists.

    Raises ``ValueError`` if any setting fails allowlist validation.
    """
    codec, container, crf = _checked(video_settings)
    rate = rate_text(video_settings.get('framerate'))
    cmd = [resolve_ffmpeg_executable(), '-y', *PROGRESS_ARGS, '-framerate', rate, '-start_number', '1',
           '-i', frame_pattern]
    if codec in YUV420_CODECS:
        cmd.extend(['-vf', CROP_TO_EVEN])
    cmd.extend(['-c:v', codec, *_codec_args(codec, crf, container), output_path])
    return cmd


def build_sequence_video_command(frame_pattern, output_path, video_settings, rate, start_number=0, frames=None):
    """FR-SV-3: frames to a shot video at ``-framerate num/den`` with the fixed track timescale (D13)."""
    codec, container, crf = _checked(video_settings)
    cmd = [resolve_ffmpeg_executable(), '-y', *PROGRESS_ARGS, '-framerate', rate_text(rate),
           '-start_number', str(int(start_number)), '-i', frame_pattern]
    if frames is not None:
        cmd.extend(['-frames:v', str(int(frames))])
    cmd.extend(['-c:v', codec, *_codec_args(codec, crf, container), *timescale_args(container, rate), output_path])
    return cmd


def concat_list_text(paths):
    """The concat demuxer list: ``file '<path>'`` per line, each ``'`` written as ``'\\''`` (FR-SV-4).

    Raises ``ValueError`` for a relative path or one with a line break.
    """
    lines = []
    for path in paths:
        text = str(path)
        if not os.path.isabs(text) or '\n' in text or '\r' in text or '\0' in text:
            raise ValueError("A concat path must be absolute and on one line.")
        lines.append("file '" + text.replace("'", "'\\''") + "'\n")
    return ''.join(lines)


def build_concat_command(list_path, output_path, container, rate):
    """D13: join shot videos by stream copy; ``-safe 0`` always with ``-protocol_whitelist file``."""
    if container not in VIDEO_CONTAINERS:
        raise ValueError(f"Invalid container '{container}'.")
    return [resolve_ffmpeg_executable(), '-y', *PROGRESS_ARGS, '-f', 'concat', '-safe', '0',
            '-protocol_whitelist', 'file', '-i', list_path, '-c', 'copy',
            *timescale_args(container, rate), output_path]


def build_mux_command(video_path, wav_path, output_path, container, rate):
    """FR-SV-6: one video and one audio stream, the video copied, the audio codec from the fixed map."""
    if container not in VIDEO_AUDIO_CODECS:
        raise ValueError(f"Invalid container '{container}'.")
    return [resolve_ffmpeg_executable(), '-y', *PROGRESS_ARGS, '-i', video_path, '-i', wav_path,
            '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'copy', '-c:a', *VIDEO_AUDIO_CODECS[container],
            *timescale_args(container, rate), output_path]


def build_probe_command(video_path):
    """List a video's packets (``framecrc`` on stdout, by stream copy; U-8, ffmpeg only, no ffprobe)."""
    return [resolve_ffmpeg_executable(), '-hide_banner', '-nostdin', '-v', 'error',
            '-i', video_path, '-map', '0:v:0', '-c', 'copy', '-f', 'framecrc', '-']
