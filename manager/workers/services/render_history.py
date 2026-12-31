# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Reading the render history, newest first, a page at a time (#885).

A page starts after a place in the list (end and id of the last record seen), not at a number of rows: records
that arrive meanwhile move nothing.  Every read has a start of its period, so that a rare result does not make the
database read the whole table.

A record's job may be gone, and SQLite can give its id to a new job after a migration.  :func:`_jobs_of` takes a
job for the record's only when it is of the same project and was submitted before the try started.  Names are the
copied ones, as they were when the try ended.
"""

import re
from datetime import datetime, timedelta, timezone as dt_timezone

from django.db.models import F, Max, Q
from django.utils import timezone

from ..constants_project_cards import RenderKind
from ..models import Job, JobStatus, PieceKind, RecordResult, RenderRecord
from ..piece_names import frame_name
from ..tile_images import tile_place
from .claim_device import rendered_on
from .render_records import RECORDS_KEPT_DAYS

DEFAULT_DAYS = 7
_MAX_ID = 2 ** 63 - 1
_PLACE = re.compile(r'([0-9]{20})-([0-9]{1,19})')
_PLACE_TIME = '%Y%m%d%H%M%S%f'
_COLUMNS = (
    'pk', 'job_id', 'project_id', 'project_name', 'render_name', 'piece_kind', 'frame', 'tile_row', 'tile_column',
    'first_shot', 'last_shot', 'part_of_shot', 'worker_name', 'renderer', 'render_engine', 'device', 'started_at',
    'ended_at', 'seconds', 'result', 'claim_generation')
# The kind of render a piece belongs to, and the job's link to that render.
_RENDER_OF = {
    PieceKind.IMAGE: (RenderKind.SINGLE, 'pk'),
    PieceKind.FRAME: (RenderKind.ANIMATION, 'animation'),
    PieceKind.FRAME_TILE: (RenderKind.ANIMATION, 'animation'),
    PieceKind.TILE: (RenderKind.TILED, 'tiled_job'),
    PieceKind.SHOTS: (RenderKind.SEQUENCE, 'sequence_submission'),
}


def place_of(row):
    """The place of a record in the list, as text for an address."""
    return f"{row['ended_at'].astimezone(dt_timezone.utc).strftime(_PLACE_TIME)}-{row['pk']}"


def read_place(text):
    """``(end, id)`` of a :func:`place_of` text; ``ValueError`` for any other."""
    found = _PLACE.fullmatch(text)
    if found is None or int(found[2]) > _MAX_ID:
        raise ValueError("not a place in the list")
    return datetime.strptime(found[1], _PLACE_TIME).replace(tzinfo=dt_timezone.utc), int(found[2])


def period_start(since, now=None):
    """The start of the period to read: ``since``, by default a week ago, never before the oldest kept record."""
    now = now or timezone.now()
    if since is None:
        return now - timedelta(days=DEFAULT_DAYS)
    return min(max(since, now - timedelta(days=RECORDS_KEPT_DAYS)), now)


def filtered(records, since, *, project=None, worker_pk=None, result=None, search='', with_machines=False):
    """``records`` narrowed to a period and what the caller asked for.

    The names of machines are searched only ``with_machines``: a hit would tell a person of one.
    """
    records = records.filter(ended_at__gte=since)
    if project is not None:
        records = records.filter(project=project)
    if worker_pk is not None:
        records = records.filter(worker=worker_pk)
    if result:
        records = records.filter(result=result)
    if search:
        named = Q(project_name__icontains=search) | Q(render_name__icontains=search)
        records = records.filter(named | Q(worker_name__icontains=search) if with_machines else named)
    return records


def _piece(row):
    """``Frame 12``, ``Tile 1, 2``, ``Shots 3 to 5`` or ``Part of shot 3``; ``None`` for a single image."""
    kind = row['piece_kind']
    if kind == PieceKind.IMAGE:
        return None
    if kind == PieceKind.SHOTS:
        first, last = row['first_shot'], row['last_shot']
        if first is None:
            return None
        if first != last:
            return f"Shots {first} to {last}"
        return f"Part of shot {first}" if row['part_of_shot'] else f"Shot {first}"
    if kind == PieceKind.FRAME:
        return frame_name(row['frame'])
    place = '' if row['tile_row'] is None else f" {tile_place(row['tile_column'], row['tile_row'])}"
    return f"Tile{place}" if kind == PieceKind.TILE else f"{frame_name(row['frame'])}, tile{place}"


def _jobs_of(rows):
    """``{record id: its job}`` for the jobs that still exist (one query)."""
    jobs = {job['pk']: job for job in Job.objects.filter(pk__in={row['job_id'] for row in rows}).order_by().values(
        'pk', 'status', 'claim_generation', 'submitted_at', 'thumbnail', 'animation', 'tiled_job',
        'sequence_submission', project=F('asset__project'))}
    return {row['pk']: job for row in rows if (job := jobs.get(row['job_id'])) is not None
            and job['project'] == row['project_id'] and job['submitted_at'] <= row['started_at']}


def _last_claims(rows):
    """``{(job, project): newest recorded claim}`` for failed tries whose job is gone (one query, or none)."""
    ids = {row['job_id'] for row in rows}
    if not ids:
        return {}
    found = RenderRecord.objects.filter(job__in=ids).order_by().values_list('job_id', 'project_id')
    return {(job, project): claim for job, project, claim in found.annotate(Max('claim_generation'))}


def _tried_again(row, job, last_claims):
    """Whether the piece of a failed try went back into the queue; ``None`` for the other results.

    A job that exists says so itself.  Of a deleted one only a later record can.
    """
    if row['result'] != RecordResult.FAILED:
        return None
    if job is not None:
        return job['status'] != JobStatus.ERROR or job['claim_generation'] > row['claim_generation']
    return last_claims.get((row['job_id'], row['project_id']), 0) > row['claim_generation']


def _entry(row, job, tried_again, with_machines):
    kind, link = _RENDER_OF[row['piece_kind']]
    device = rendered_on(row['result'], row['started_at'], row['renderer'], row['render_engine'], row['device']) \
        if with_machines else (None, None)
    # A later try has a picture of its own; a failed or canceled one has none.
    is_its_picture = (job is not None and row['result'] == RecordResult.DONE and job['status'] == JobStatus.DONE
                      and job['claim_generation'] == row['claim_generation'])
    return {
        'id': row['pk'], 'project': row['project_id'] if row['existing_project'] is not None else None,
        'project_name': row['project_name'], 'render_kind': kind, 'render': None if job is None else job[link],
        'render_name': row['render_name'], 'job': None if job is None else job['pk'], 'piece': _piece(row),
        'thumbnail': (job['thumbnail'] or None) if is_its_picture else None, 'result': row['result'],
        'tried_again': tried_again, 'renderer': row['renderer'], 'started_at': row['started_at'],
        'ended_at': row['ended_at'], 'render_time_seconds': row['seconds'],
        'machine': (row['worker_name'] or None) if with_machines else None,
        'rendered_on': device[0], 'rendered_on_unknown': device[1],
    }


def page_of(records, after, limit, with_machines):
    """``(entries, place of the next page or None)`` of ``records``; at most three queries, whatever the limit.

    ``after``: ``(end, id)`` from :func:`read_place`, or ``None`` for the first page.
    """
    if after is not None:
        end, pk = after
        records = records.filter(Q(ended_at__lt=end) | Q(pk__lt=pk), ended_at__lte=end)
    rows = list(records.order_by('-ended_at', '-pk').values(*_COLUMNS, existing_project=F('project__name'))[:limit + 1])
    more, rows = len(rows) > limit, rows[:limit]
    jobs = _jobs_of(rows)
    last_claims = _last_claims([row for row in rows if row['result'] == RecordResult.FAILED and row['pk'] not in jobs])
    entries = [_entry(row, jobs.get(row['pk']), _tried_again(row, jobs.get(row['pk']), last_claims), with_machines)
               for row in rows]
    return entries, place_of(rows[-1]) if more else None
