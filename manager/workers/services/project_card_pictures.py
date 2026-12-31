# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The picture of a project card (#859): storage names of thumbnails that already exist, none is made here.

A tile's own picture is never used, it is only a part of one.  A finished piece of an Unreal sequence has a
thumbnail of its own (#861) and counts like any other job.
"""

from django.db.models import F, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce

from ..constants import UnrealKind
from ..models import Animation, Job, JobStatus, TiledJob
from .project_card_queries import SOURCES, newest_jobs, newest_per_project

_HAS_PICTURE = Q(thumbnail__gt='')  # neither null nor empty
_NEWEST = (F('at').desc(), F('pk').desc())


def piece_pictures(kind, render_ids):
    """``{render id: name}``: the thumbnail of the newest finished frame or piece of each render (one query).

    For Unreal sequences, and for animations without a thumbnail: a frame whose worker sent the thumbnail
    along does not update the animation's.
    """
    source = SOURCES[kind]
    pieces = Job.objects.filter(
        _HAS_PICTURE, animation_frame__isnull=True, status=JobStatus.DONE, **{source.column: OuterRef('pk')},
    ).order_by(F('completed_at').desc(nulls_last=True), '-pk').values('thumbnail')[:1]
    rows = source.model.objects.filter(pk__in=render_ids).order_by().values_list('pk', Subquery(pieces))
    return {pk: name for pk, name in rows if name}


def project_pictures(project_ids):
    """``{project id: name}``: the newest picture of each project (at most five queries)."""
    ended = Coalesce('completed_at', 'submitted_at')
    last_tile = Job.objects.filter(animation=OuterRef('pk'), status=JobStatus.DONE).order_by(
        F('completed_at').desc(nulls_last=True)).values('completed_at')[:1]
    pictures = {
        # A frame, an image of its own, or a sequence piece.
        'job': (Job.objects.filter(
            _HAS_PICTURE, unreal_kind=UnrealKind.RENDER, tiled_job__isnull=True, animation_frame__isnull=True,
            status=JobStatus.DONE).order_by().annotate(at=ended), 'asset__project'),
        # An animation in tiles, whose frames are no jobs.
        'animation': (Animation.objects.filter(_HAS_PICTURE).exclude(tiling_config='NONE').annotate(
            at=Coalesce('completed_at', Subquery(last_tile), 'submitted_at')), 'project'),
        'tiled': (TiledJob.objects.filter(_HAS_PICTURE).annotate(at=ended), 'project'),
    }
    picks = newest_per_project(
        project_ids, {key: rows for key, (rows, _project) in pictures.items() if key != 'job'}, _NEWEST)
    picks['job'] = newest_jobs(project_ids, pictures['job'][0], _NEWEST)
    newest = {}
    for key, (rows, project) in pictures.items():
        if picks[key]:
            for project_id, at, name in rows.filter(pk__in=picks[key]).values_list(project, 'at', 'thumbnail'):
                newest[project_id] = max(newest.get(project_id, (at, name)), (at, name))
    return {project_id: name for project_id, (_at, name) in newest.items()}
