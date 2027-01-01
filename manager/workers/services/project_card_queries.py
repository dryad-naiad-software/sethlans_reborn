# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The database side of the project cards (#859): which render is a project's current one, and its counts.

A project's *renders* are its animations, tiled jobs, Unreal sequence versions, and the render jobs that
belong to none of them.  Everything is chosen and counted by the database, never by reading all jobs, and
the number of queries does not depend on the number of projects, renders or jobs.

The newest render of each project is a correlated ``ORDER BY ... LIMIT 1`` subquery, which every supported
database has.  The newest job is found with ``ROW_NUMBER`` in one pass instead: a job reaches its project only
through its scene, so a subquery would read the jobs again for every project.

The order: a group of 0 (something renders), 1 (waits, or is being put together) or 2 (ended), then the time,
creation for the open ones and the end for the others, then the id.
"""

from dataclasses import dataclass

from django.db.models import Case, Count, Exists, F, IntegerField, Max, OuterRef, Q, Subquery, Value, When, Window
from django.db.models.functions import Coalesce, RowNumber

from ..constants import UnrealKind
from ..constants_project_cards import RenderKind
from ..constants_sequence import SequenceStatus, ShotStatus
from ..constants_video import VideoStatus
from ..models import (
    Animation, AnimationFrame, AnimationFrameStatus, AnimationVideo, Asset, Job, JobStatus, Project, SequenceShot,
    SequenceSubmission, TiledJob,
)
from .project_card_rules import Pieces
from .render_action_rules import PAUSABLE, RESUMABLE

SINGLE = Q(unreal_kind=UnrealKind.RENDER, animation__isnull=True, tiled_job__isnull=True,
           sequence_submission__isnull=True)
_RUNNING, _READY = Q(status=JobStatus.RENDERING), PAUSABLE
_UNFINISHED = (JobStatus.QUEUED, JobStatus.RENDERING)
_OPEN_STATUSES = (SequenceStatus.DISCOVERING, SequenceStatus.QUEUED, SequenceStatus.RENDERING, SequenceStatus.ASSEMBLING)
HELD_SINCE = 'asset__card_hold_since'  # Unreal work only (#785)
_BASE_FIELDS = ('pk', 'name', 'status', 'completed_at', 'group', 'at')


@dataclass(frozen=True)
class Source:
    """Where the renders of one kind are: ``project`` leads to the project, ``column`` from a job to them."""

    model: type
    fields: tuple = ()
    column: str | None = None
    project: str = 'project'


SOURCES = {
    RenderKind.ANIMATION: Source(
        Animation, ('thumbnail', 'video_open', 'start_frame', 'end_frame', 'frame_step', 'tiling_config'), 'animation_id'),
    RenderKind.TILED: Source(TiledJob, ('thumbnail', 'tile_count_x', 'tile_count_y'), 'tiled_job_id'),
    RenderKind.SINGLE: Source(Job, ('thumbnail', 'is_paused', HELD_SINCE), project='asset__project'),
    RenderKind.SEQUENCE: Source(SequenceSubmission, (HELD_SINCE,), 'sequence_submission_id'),
}


def _something_renders(kind, queue_paused):
    """Of a render in RENDERING: a piece runs, or one waits that no pause (and no hold, #785) holds back."""
    source = SOURCES[kind]
    pieces = Job.objects.filter(unreal_kind=UnrealKind.RENDER, **{source.column: OuterRef('pk')})
    running = Q(Exists(pieces.filter(_RUNNING)))
    if queue_paused:
        return running
    free = Q(project__is_paused=False)
    if HELD_SINCE in source.fields:
        free &= Q(**{f'{HELD_SINCE}__isnull': True})
    return free & Exists(pieces.filter(_RUNNING | _READY)) | running


def _nothing_left(kind):
    """Of an animation or tiled job that is still open: no piece can run and no frame is being joined.

    Only a row from before #862 is like this: deleting a piece did not settle its parent then.  Today the
    delete, a piece that ends, a frame that is joined and the spawning of the pieces each write the parent
    in their own transaction, so none of them looks like it.
    """
    left = Q(Exists(Job.objects.filter(status__in=_UNFINISHED, **{SOURCES[kind].column: OuterRef('pk')})))
    if kind == RenderKind.ANIMATION:
        left |= Q(Exists(AnimationFrame.objects.filter(
            animation=OuterRef('pk'), status=AnimationFrameStatus.ASSEMBLING)))
    return Q(status__in=_UNFINISHED) & ~left


def renders(kind):
    """The renders of ``kind``: of the jobs only those that belong to no larger render."""
    rows = SOURCES[kind].model.objects.order_by()
    return rows.filter(SINGLE) if kind == RenderKind.SINGLE else rows


def _ranked(kind, queue_paused):
    """The renders of ``kind`` with their ``group`` and the time ``at`` that orders them within it."""
    rows = renders(kind)
    live = Q(status=JobStatus.RENDERING)
    if kind != RenderKind.SINGLE:
        live &= _something_renders(kind, queue_paused)
    whens = [When(live, then=Value(0)), When(status__in=_OPEN_STATUSES, then=Value(1))]
    if kind in (RenderKind.ANIMATION, RenderKind.TILED):
        whens.insert(1, When(_nothing_left(kind), then=Value(2)))
    if kind == RenderKind.ANIMATION:
        videos = AnimationVideo.objects.filter(
            animation=OuterRef('pk'), status__in=(VideoStatus.PENDING, VideoStatus.ASSEMBLING))
        rows = rows.annotate(video_open=Exists(videos))
        whens.append(When(status=JobStatus.DONE, video_open=True, then=Value(1)))
    return rows.annotate(group=Case(*whens, default=Value(2), output_field=IntegerField())).annotate(
        at=Case(When(group=2, then=Coalesce('completed_at', 'submitted_at')), default=F('submitted_at')))


def render_rows(kind, render_ids, queue_paused, extra=(), expressions=None):
    """What ``project_cards.shown_renders`` needs of these renders, and the ``extra`` columns (one query)."""
    source = SOURCES[kind]
    return list(_ranked(kind, queue_paused).filter(pk__in=render_ids).values(
        *_BASE_FIELDS, *source.fields, *extra, **(expressions or {}), project_ref=F(f'{source.project}_id')))


def newest_per_project(project_ids, newest_of, order):
    """``{key: [pk]}``: of each queryset of ``newest_of``, the first row in ``order`` of each project (one query)."""
    picks = {
        f'_pick_{key}': Subquery(rows.filter(project=OuterRef('pk')).order_by(*order).values('pk')[:1])
        for key, rows in newest_of.items()
    }
    found = list(Project.objects.filter(pk__in=project_ids).order_by().annotate(**picks).values(*picks))
    return {key: [row[f'_pick_{key}'] for row in found if row[f'_pick_{key}'] is not None] for key in newest_of}


def newest_jobs(project_ids, jobs, order):
    """The pk of the first of ``jobs`` in ``order`` of each project (one query)."""
    place = Window(RowNumber(), partition_by=F('asset__project'), order_by=order)
    return list(jobs.filter(asset__project__in=project_ids).annotate(_place=place).filter(_place=1).values_list(
        'pk', flat=True))


def current_renders(project_ids, queue_paused):
    """``{project id: (kind, row)}``: the render each project shows; a project without renders is left out."""
    ranked = {kind: _ranked(kind, queue_paused) for kind in SOURCES}
    order = (F('group').asc(), F('at').desc(), F('pk').desc())
    parents = {kind: rows for kind, rows in ranked.items() if kind != RenderKind.SINGLE}
    picks = newest_per_project(project_ids, parents, order)
    picks[RenderKind.SINGLE] = newest_jobs(project_ids, ranked[RenderKind.SINGLE], order)
    chosen = {}
    for kind in SOURCES:
        for row in render_rows(kind, picks[kind], queue_paused) if picks[kind] else ():
            best = chosen.get(row['project_ref'])
            if best is None or _order(row) < _order(best[1]):
                chosen[row['project_ref']] = (kind, row)
    return chosen


def _order(row):
    return row['group'], -row['at'].timestamp()


def piece_counts(column, render_ids):
    """``{render id: Pieces}`` from the jobs of these renders (one query)."""
    render, sound = Q(unreal_kind=UnrealKind.RENDER), Q(unreal_kind=UnrealKind.AUDIO)

    def counted(condition):
        return Count('pk', filter=condition)

    rows = Job.objects.filter(**{f'{column}__in': render_ids}).order_by().values(column).annotate(
        running=counted(render & _RUNNING), ready=counted(render & _READY),
        held=counted(render & RESUMABLE),
        done=counted(render & Q(status=JobStatus.DONE)), failed=counted(render & Q(status=JobStatus.ERROR)),
        canceled=counted(render & Q(status=JobStatus.CANCELED)),
        sound_runs=counted(sound & _RUNNING), sound_waits=counted(sound & Q(status=JobStatus.QUEUED)))
    return {row.pop(column): Pieces(**row) for row in rows}


def frame_counts(animation_ids):
    """``{animation id: (done, failed, canceled)}`` frames of tiled animations (two queries).

    A frame has no canceled state: one in ERROR with canceled tiles and no failed one was canceled.
    """
    frames = AnimationFrame.objects.filter(animation__in=animation_ids).order_by()
    tiles = Job.objects.filter(animation_frame=OuterRef('pk'))
    canceled = dict(frames.filter(
        Exists(tiles.filter(status=JobStatus.CANCELED)), ~Exists(tiles.filter(status=JobStatus.ERROR)),
        status=AnimationFrameStatus.ERROR,
    ).values_list('animation_id').annotate(n=Count('pk')))
    rows = frames.values_list('animation_id').annotate(
        done=Count('pk', filter=Q(status=AnimationFrameStatus.DONE)),
        error=Count('pk', filter=Q(status=AnimationFrameStatus.ERROR)))
    return {pk: (done, error - canceled.get(pk, 0), canceled.get(pk, 0)) for pk, done, error in rows}


def shot_counts(submission_ids):
    """``{submission id: (total, done, failed, canceled)}`` shots (one query)."""
    rows = SequenceShot.objects.filter(submission__in=submission_ids).order_by().values_list('submission_id').annotate(
        total=Count('pk'), done=Count('pk', filter=Q(status=ShotStatus.DONE)),
        failed=Count('pk', filter=Q(status=ShotStatus.ERROR)),
        canceled=Count('pk', filter=Q(status=ShotStatus.CANCELED)))
    return {pk: counts for pk, *counts in rows}


def _newest(rows, project, *times, **counts):
    newest = {f'_t{number}': Max(name) for number, name in enumerate(times)}
    for row in rows.order_by().values(project).annotate(**counts, **newest):
        yield row[project], sum(row[name] for name in counts), [row[name] for name in newest if row[name] is not None]


def activity(project_ids):
    """``{project id: (number of renders, [newest times])}``: starts, ends and creations (six queries)."""
    def of(model, project):
        return model.objects.filter(**{f'{project}__in': project_ids})

    sources = [
        _newest(of(Job, 'asset__project'), 'asset__project', 'submitted_at', 'started_at', 'completed_at',
                renders=Count('pk', filter=SINGLE)),
        _newest(of(Asset, 'project'), 'project', 'created_at'),
        _newest(of(AnimationVideo, 'animation__project'), 'animation__project', 'created_at', 'completed_at'),
        *(_newest(of(model, 'project'), 'project', 'submitted_at', 'completed_at', renders=Count('pk'))
          for model in (Animation, TiledJob, SequenceSubmission)),
    ]
    found = {}
    for source in sources:
        for project_id, renders, times in source:
            total, known = found.get(project_id, (0, []))
            found[project_id] = (total + renders, known + times)
    return found
