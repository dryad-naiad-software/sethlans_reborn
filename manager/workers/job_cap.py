# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The most jobs one request may create (UR-DO-5): 100,000, frames times tiles, for everyone.

Checked in the serializers before anything is created, so a refused request leaves no row behind.
"""

from rest_framework import serializers

from .constants import TilingConfiguration

MAX_JOBS_PER_REQUEST = 100_000
TOO_MANY_JOBS = "One request may create at most 100,000 jobs (frames times tiles); this one would create {count:,}."


def check_job_cap(count):
    """Raise the 400 when ``count`` jobs are more than one request may create."""
    if count > MAX_JOBS_PER_REQUEST:
        raise serializers.ValidationError(TOO_MANY_JOBS.format(count=count))


def animation_job_count(animation):
    """The jobs an unsaved ``animation`` would create: one per frame, times its tiles when it is tiled."""
    frames = len(range(animation.start_frame, animation.end_frame + 1, animation.frame_step))
    if animation.tiling_config == TilingConfiguration.NONE:
        return frames
    tile_x, tile_y = animation.get_tile_counts()
    return frames * tile_x * tile_y
