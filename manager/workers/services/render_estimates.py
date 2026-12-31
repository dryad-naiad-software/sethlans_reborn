# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Estimated time left of a render and progress of its running pieces, from the stored job times (#857).

A *render* is an animation, a tiled job or an Unreal sequence version; its *pieces* are its render jobs,
linked by one of :data:`RENDER_COLUMNS`.  Memory tests, shot discovery and sound jobs are never pieces.
Every tile of a render is the same share of a frame, so a tile counts as one unit of work: the
size of the unit cancels out.  Only ``started_at`` and ``completed_at`` are read: ``render_time_seconds``
may be left over from an earlier try.  Both times are the manager's (#858), and a Blender job's end comes after
its picture was uploaded.  Jobs that finished before #858 may have an end by their worker's clock, so an end
that is not after its start is left out.

The rules are in ``estimate_rules``.  Read-only, and the number of queries never depends on the number of
rows: :func:`seconds_left_of` needs one while nothing of the rows renders, else four; :func:`percents_of`
one per kind of render among the running jobs.
"""

from django.db.models import Count, F, Q, Sum, Window
from django.db.models.functions import RowNumber
from django.utils import timezone

from ..constants import UnrealKind
from ..models import Job, JobStatus, QueueSetting
from . import estimate_rules as rules

NEWEST_PIECES = 50
RENDER_COLUMNS = ('animation_id', 'tiled_job_id', 'sequence_submission_id')
_SIZE_FIELDS = ('start_frame', 'end_frame', 'unreal_lead_in_frames')
_WORK = F('end_frame') - F('start_frame') + 1 + F('unreal_lead_in_frames')


def _pieces():
    return Job.objects.filter(unreal_kind=UnrealKind.RENDER).order_by()


def _work(start_frame, end_frame, lead_in):
    """``_WORK`` in Python: the frames a piece renders (1 for a Blender frame or tile)."""
    return end_frame - start_frame + 1 + lead_in


def _paces(column, render_ids):
    """``{render id: seconds per unit of work}`` from the newest finished pieces of each render (one query).

    A piece without a start or an end, or whose end is not after its start, is left out.
    """
    newest = Window(RowNumber(), partition_by=F(column), order_by=[F('completed_at').desc(), F('pk').desc()])
    rows = _pieces().filter(
        status=JobStatus.DONE, completed_at__gt=F('started_at'), **{f'{column}__in': sorted(render_ids)},
    ).annotate(_newest=newest).filter(_newest__lte=NEWEST_PIECES).values_list(
        column, 'started_at', 'completed_at', *_SIZE_FIELDS)
    finished = {}
    for render_id, started_at, completed_at, *size in rows:
        finished.setdefault(render_id, []).append((_work(*size), (completed_at - started_at).total_seconds()))
    return {render_id: rules.pace_of(pieces) for render_id, pieces in finished.items()}


def _running(column, render_ids):
    """``{render id: [(work, started_at)]}`` of the pieces that render now.

    Reads the running pieces of the whole farm (never more than its machines can hold), so a long
    list of renders makes no long query.
    """
    running = {}
    rows = _pieces().filter(status=JobStatus.RENDERING, **{f'{column}__isnull': False}).values_list(
        column, 'started_at', *_SIZE_FIELDS)
    for render_id, started_at, *size in rows:
        if render_id in render_ids:
            running.setdefault(render_id, []).append((_work(*size), started_at))
    return running


def _work_left(column, render_ids):
    """``{render id: work of the pieces that will render by themselves}``: the running and the waiting ones.

    A failed, canceled or paused piece needs somebody first, so it does not count until it waits again.
    A render whose waiting pieces are held by its project's or the queue's pause is left out: nobody knows
    when it ends.
    """
    waiting = Q(status=JobStatus.QUEUED, is_paused=False)
    held = waiting
    if not QueueSetting.objects.filter(queue_paused=True).exists():
        held &= Q(asset__project__is_paused=True)
    rows = _pieces().filter(
        waiting | Q(status=JobStatus.RENDERING), **{f'{column}__in': sorted(render_ids)},
    ).values(column).annotate(_left=Sum(_WORK), _held=Count('pk', filter=held))
    return {row[column]: row['_left'] for row in rows if not row['_held']}


def seconds_left_of(column, render_ids, now=None):
    """``{render id: estimated seconds left}``, rounded for showing; a render without an estimate is left out.

    ``column``: the one of :data:`RENDER_COLUMNS` that links a job to these renders.  Covers the pictures
    only, not joining tiles, sound or video.
    """
    running = _running(column, set(render_ids))
    if not running:
        return {}
    now = now or timezone.now()
    paces, work_left = _paces(column, running), _work_left(column, running)
    return {
        render_id: rules.shown_seconds(rules.seconds_left(work_left[render_id], pieces, paces[render_id], now))
        for render_id, pieces in running.items() if paces.get(render_id) and render_id in work_left
    }


def percents_of(jobs, now=None):
    """``{job id: estimated percent}`` of the running pieces among ``jobs``; any other job is left out."""
    running = [job for job in jobs if job.status == JobStatus.RENDERING and job.unreal_kind == UnrealKind.RENDER]
    now, percents = now or timezone.now(), {}
    for column in RENDER_COLUMNS:
        pieces = [job for job in running if getattr(job, column) is not None]
        paces = _paces(column, {getattr(job, column) for job in pieces}) if pieces else {}
        for job in pieces:
            pace = paces.get(getattr(job, column))
            if pace:
                work = _work(*(getattr(job, field) for field in _SIZE_FIELDS))
                percents[job.pk] = rules.percent_done(work, job.started_at, pace, now)
    return percents


def _reported_cards(worker):
    status = worker.card_status if isinstance(worker.card_status, dict) else {}
    return status.get('cards') or []


def held_job_percents(workers, now=None):
    """``{(worker id, job id): estimated percent or None}`` of the jobs the workers' cards say they hold.

    Only a job that renders on that same worker: a card report is the worker's own word and may be old.
    """
    held = {card['job_id'] for worker in workers for card in _reported_cards(worker) if card.get('job_id')}
    if not held:
        return {}
    jobs = list(Job.objects.filter(pk__in=sorted(held), status=JobStatus.RENDERING).only(
        'status', 'unreal_kind', 'assigned_worker_id', 'started_at', *_SIZE_FIELDS, *RENDER_COLUMNS))
    percents = percents_of(jobs, now)
    return {(job.assigned_worker_id, job.pk): percents.get(job.pk) for job in jobs}


def with_percents(card_status, worker_id, percents):
    """A copy of ``card_status`` with ``estimated_percent`` beside each held job that renders on this worker."""
    cards = [
        {**card, 'estimated_percent': percents[worker_id, card['job_id']]}
        if (worker_id, card.get('job_id')) in percents else card
        for card in card_status.get('cards') or []
    ]
    return {**card_status, 'cards': cards}
