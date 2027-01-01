# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What each machine renders now, for the worker list (#868, #878): the job, its project, piece, progress and picture.

Read-only, with a number of queries that depends on the kinds of render that run, never on how many machines
or jobs there are.
"""

from django.db.models import F, OuterRef, Subquery

from ..constants import UnrealKind
from ..constants_project_cards import RenderKind
from ..models import Job, JobStatus, SequenceShot
from ..piece_names import NAME_FIELDS, piece_name
from .claim_device import running_card_keys
from .project_card_pictures import piece_pictures
from .project_card_queries import SOURCES
from .render_estimates import RENDER_COLUMNS, SIZE_FIELDS, percents_of

# What runs when it is no render.
_OTHER_WORK = {
    UnrealKind.PILOT: 'Memory test', UnrealKind.AUDIO: 'Sound', UnrealKind.SHOTS: 'Reading the shots',
}


def _shot(order):
    """The name of the first shot in ``order`` whose frames a sequence piece renders."""
    return Subquery(SequenceShot.objects.filter(
        submission=OuterRef('sequence_submission'), start_frame__lte=OuterRef('end_frame'),
        end_frame__gt=OuterRef('start_frame'),  # a shot's end is exclusive, a job's is not
    ).order_by(order).values('name')[:1])


def _jobs():
    return list(Job.objects.filter(status=JobStatus.RENDERING, assigned_worker__isnull=False).only(
        'status', 'unreal_kind', 'assigned_worker_id', 'started_at', 'renderer', 'render_engine', 'claim_device',
        *NAME_FIELDS, *SIZE_FIELDS, *RENDER_COLUMNS,
    ).annotate(
        project_id=F('asset__project_id'), project_name=F('asset__project__name'),
        animation_picture=F('animation__thumbnail'), tiled_picture=F('tiled_job__thumbnail'),
        first_shot=_shot('start_frame'), last_shot=_shot('-start_frame'),
    ).order_by(F('started_at').asc(nulls_first=True), 'pk'))  # PostgreSQL would put a missing start last


def _piece(job):
    """Which part of its render ``job`` is, or what else it does; ``None`` for an image of its own."""
    if job.unreal_kind != UnrealKind.RENDER:
        return _OTHER_WORK.get(job.unreal_kind)
    if job.sequence_submission_id:
        return job.first_shot if job.first_shot == job.last_shot else f'{job.first_shot} to {job.last_shot}'
    if job.animation_id or job.tiled_job_id:
        return piece_name({name: getattr(job, name) for name in NAME_FIELDS})
    return None


def _pictures(jobs):
    """``{job id: storage name}``: the picture a project card shows for the render of each job."""
    pictures = {job.pk: job.animation_picture or job.tiled_picture for job in jobs}
    for kind in (RenderKind.ANIMATION, RenderKind.SEQUENCE):
        column = SOURCES[kind].column
        bare = {job.pk: getattr(job, column) for job in jobs if getattr(job, column) and not pictures[job.pk]}
        found = piece_pictures(kind, set(bare.values())) if bare else {}
        pictures.update({pk: found.get(render) for pk, render in bare.items()})
    return pictures


def running_jobs(now=None):
    """``{worker id: [job]}``: what each machine renders now, in the order the jobs were claimed.

    The fields are those of ``WorkerRunningJobSerializer``.  The order tells which of two jobs on one card is the
    newer one (#916): a finished picture stays RENDERING while it is uploaded, and its card takes the next job.

    From the farm's own rows, never from a card report: a render on the processor sits on no card.  A
    machine that is offline keeps its job until the job is given back, so it is listed too.  ``is_render``
    is false for a memory test, a sound job and a shot discovery.  ``thumbnail`` is a storage name or ``None``.
    ``card_keys`` names cards: for answers to admins only.
    """
    jobs = _jobs()
    percents, pictures, running = percents_of(jobs, now), _pictures(jobs), {}
    for job in jobs:
        running.setdefault(job.assigned_worker_id, []).append({
            'id': job.pk, 'project_id': job.project_id, 'project_name': job.project_name,
            'estimated_percent': percents.get(job.pk), 'is_render': job.unreal_kind == UnrealKind.RENDER,
            'piece': _piece(job), 'thumbnail': pictures[job.pk] or None,
            'card_keys': running_card_keys(job.renderer, job.render_engine, job.claim_device),
        })
    return running
