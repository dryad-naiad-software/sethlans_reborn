# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Counts of a parent's children, read for ``parent_status.py`` (issue #219).

Reads only; the caller holds the parent row, so the counts are current.
"""

from django.db.models import Count, Q, Sum

from .models import AnimationFrameStatus, JobStatus
from .parent_status_rules import ChildSummary
from .piece_names import NAME_FIELDS, frame_name, piece_name


def summarize_jobs(queryset):
    """Return a ``ChildSummary`` for a ``Job`` queryset (one query)."""
    agg = queryset.aggregate(
        total=Count('id'),
        queued=Count('id', filter=Q(status=JobStatus.QUEUED)),
        done=Count('id', filter=Q(status=JobStatus.DONE)),
        error=Count('id', filter=Q(status=JobStatus.ERROR)),
        canceled=Count('id', filter=Q(status=JobStatus.CANCELED)),
        render_time=Sum(
            'render_time_seconds', filter=Q(status=JobStatus.DONE),
        ),
    )
    agg['render_time'] = agg['render_time'] or 0
    return ChildSummary(**agg)


def first_failed_job(queryset):
    """Return ``(plain name, error_message)`` of the first failed job, or None (#875)."""
    row = queryset.filter(
        status=JobStatus.ERROR,
    ).exclude(error_message='').order_by('start_frame', 'pk').values(*NAME_FIELDS, 'error_message').first()
    return (piece_name(row, within_frame=True), row['error_message']) if row else None


def summarize_frames(animation):
    """Return a frame-level ``ChildSummary`` for a tiled animation.

    ``queued`` is either 0 (some tile job has started or a frame is DONE)
    or ``total``; only ``started > 0`` matters to the rules.
    """
    agg = animation.frames.aggregate(
        total=Count('id'),
        done=Count('id', filter=Q(status=AnimationFrameStatus.DONE)),
        error=Count('id', filter=Q(status=AnimationFrameStatus.ERROR)),
        render_time=Sum(
            'render_time_seconds', filter=Q(status=AnimationFrameStatus.DONE),
        ),
    )
    started = agg['done'] > 0 or animation.jobs.exclude(
        status=JobStatus.QUEUED,
    ).exists()
    agg['queued'] = 0 if started else agg['total']
    agg['render_time'] = agg['render_time'] or 0
    return ChildSummary(**agg)


def first_failed_frame(animation):
    row = animation.frames.filter(
        status=AnimationFrameStatus.ERROR,
    ).exclude(error_message='').order_by('frame_number').values_list(
        'frame_number', 'error_message',
    ).first()
    return (frame_name(row[0]), row[1]) if row else None
