# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A canceled animation or tiled job stays canceled (#874).

``cancel/`` and the project's ``cancel_all_jobs/`` (``services/cancel_render.py``) cancel every open piece and
write CANCELED on the parent.
Refreshes still come afterwards: of a piece that finished just before the cancel, of a frame whose tiles
were being joined, of a piece that is deleted.  None of them may turn the render into DONE, ERROR or
RENDERING.  Only a requeue lifts it: then one of its jobs waits again.

An animation without tiles whose canceled frames are all deleted has nothing left to requeue, so it stays
CANCELED for good: its finished frames can be downloaded, a video cannot be made.
"""

from django.db.models import Sum

from .constants import TilingConfiguration
from .models import Animation, AnimationFrameStatus, JobStatus


def stays_canceled(parent):
    """Whether the locked ``parent`` is canceled and none of its jobs is open; its render time is brought up to date."""
    if parent.status != JobStatus.CANCELED:
        return False
    if parent.jobs.filter(status__in=(JobStatus.QUEUED, JobStatus.RENDERING)).exists():
        return False
    if isinstance(parent, Animation) and parent.tiling_config != TilingConfiguration.NONE:
        finished = parent.frames.filter(status=AnimationFrameStatus.DONE)
    else:
        finished = parent.jobs.filter(status=JobStatus.DONE)
    seconds = finished.aggregate(total=Sum('render_time_seconds'))['total'] or 0
    if seconds != parent.total_render_time_seconds:
        type(parent).objects.filter(pk=parent.pk).update(total_render_time_seconds=seconds)
    return True
