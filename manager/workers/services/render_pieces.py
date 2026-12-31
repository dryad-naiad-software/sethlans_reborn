# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The single frames or tiles of one render, a page at a time, and the first one that failed (#875).

The pieces are the render jobs of an animation or tiled job, in the order of frame and tile place: a render's
jobs are made in that order and never added later, so the id orders the tiles of a frame.  A frame whose tiles
are all finished and only their joining failed has no failed job; it stands in the list as a piece of its own,
before its tiles, with no job behind it.

Read-only.  The database sorts and cuts the list; only one page is read, whatever the number of frames.
"""

from collections import defaultdict

from django.db.models import F, IntegerField, OuterRef, Subquery, Value

from ..constants import UnrealKind
from ..constants_project_cards import RenderAction, RenderKind, RenderState
from ..constants_sequence import ShotStatus
from ..models import AnimationFrame, AnimationFrameStatus, Job, JobFailure, JobStatus, SequenceShot
from ..models.job_failures import COUNTED_TRY
from ..piece_names import NAME_FIELDS, failure_line, frame_name, piece_name
from . import project_card_queries as queries
from .claim_device import rendered_on
from .job_retry import MAX_RETRIES, join_names
from .project_card_rules import render_state
from .project_cards import single_pieces
from .render_action_rules import JOIN_FAILED
from .render_actions import actions_of

# The kinds that have such a list.
KINDS = (RenderKind.ANIMATION, RenderKind.TILED)
_JOB_COLUMNS = ('pk', *NAME_FIELDS, 'status', 'is_paused', 'priority', 'renderer', 'error_message', 'thumbnail',
                'output_file', 'render_time_seconds', 'started_at', 'render_engine', 'claim_device')
_NO_DEVICE = (None, None)
_JOB_ACTIONS = (RenderAction.CANCEL, RenderAction.RETRY)
_IN_ORDER = ('start_frame', 'pk')


def _jobs(kind, render):
    return Job.objects.filter(unreal_kind=UnrealKind.RENDER, **{queries.SOURCES[kind].column: render}).order_by()


def _failed_joins(animation):
    """The frames of ``animation`` in ERROR because their tiles could not be joined."""
    return AnimationFrame.objects.filter(
        JOIN_FAILED, animation=animation, status=AnimationFrameStatus.ERROR).order_by()


def _page(jobs, frames, offset, limit):
    """``(count, [(whether it is a frame, pk)])`` of the pieces from ``offset`` on."""
    joins = frames.count() if frames is not None else 0
    count = jobs.count() + joins
    if not joins:
        return count, [(False, pk) for pk in jobs.order_by(*_IN_ORDER).values_list('pk', flat=True)[offset:offset + limit]]

    def keys(rows, number, place):  # a frame before its tiles
        return rows.annotate(_frame=F(number), _place=Value(place, IntegerField()), _pk=F('pk')).values_list(
            '_frame', '_place', '_pk')
    both = keys(jobs, 'start_frame', 1).union(keys(frames, 'frame_number', 0), all=True)
    return count, [(place == 0, pk) for _frame, place, pk in both.order_by('_frame', '_place', '_pk')[offset:offset + limit]]


def _attempts(pks):
    """``{job id: names of the machines it failed on, one for each counted try}`` (one query)."""
    names = defaultdict(list)
    rows = JobFailure.objects.filter(COUNTED_TRY, job__in=pks).order_by('failed_at', 'pk')
    for pk, name in rows.values_list('job_id', 'worker_name'):
        names[pk].append(name)
    return names


def _attempt_note(state, names, with_machines):
    parts = [f"Failed on {join_names(list(dict.fromkeys(names)))}"] if names and with_machines else []
    if names and state in (RenderState.WAITING, RenderState.PAUSED, RenderState.RENDERING):
        parts.append(f"Retry {len(names)} of {MAX_RETRIES}")
    return '. '.join(parts) or None


def _job_pieces(pks, held_back, caller, with_machines):
    rows = list(Job.objects.filter(pk__in=pks).order_by().values(*_JOB_COLUMNS, machine=F('assigned_worker__name')))
    attempts = _attempts(pks)
    actions = actions_of(RenderKind.SINGLE, rows, {}, caller)
    for row in rows:
        pk, state = row['pk'], render_state(row['status'], single_pieces(row), held_back)
        device = rendered_on(row['status'], row['started_at'], row['renderer'], row['render_engine'],
                             row['claim_device']) if with_machines else _NO_DEVICE
        yield (False, pk), {
            'id': str(pk), 'job': pk, 'name': piece_name(row), 'state': state,
            'thumbnail': row['thumbnail'] or None, 'image': row['output_file'] or None,
            # A job that waits again may still hold the time of its last try.
            'render_time_seconds': row['render_time_seconds'] if state == RenderState.DONE else None,
            'attempt_note': _attempt_note(state, attempts[pk], with_machines),
            'reason': (row['error_message'] or None) if state == RenderState.FAILED else None,
            'machine': row['machine'] if with_machines else None,
            'rendered_on': device[0], 'rendered_on_unknown': device[1],
            'actions': [action for action in actions[pk] if action in _JOB_ACTIONS],
        }


def _frame_pieces(pks):
    for pk, number, reason in AnimationFrame.objects.filter(pk__in=pks).order_by().values_list(
            'pk', 'frame_number', 'error_message'):
        yield (True, pk), {
            'id': f'frame-{pk}', 'job': None, 'name': frame_name(number), 'state': RenderState.FAILED, 'thumbnail': None,
            'image': None, 'render_time_seconds': None, 'attempt_note': None, 'reason': reason, 'machine': None,
            'rendered_on': None, 'rendered_on_unknown': None, 'actions': [],
        }


def pieces_of(kind, row, offset, limit, failed_only, held_back, caller, with_machines):
    """``(count, [piece])`` of a ``render_pictures.find_render`` row of one of ``KINDS``.

    A piece has the fields of ``RenderPieceSerializer``; ``held_back``: the project or the whole queue is paused.
    """
    jobs = _jobs(kind, row['pk'])
    if failed_only:
        jobs = jobs.filter(status=JobStatus.ERROR)
    frames = _failed_joins(row['pk']) if row.get('tiling_config', 'NONE') != 'NONE' else None
    count, keys = _page(jobs, frames, offset, limit)
    pieces = dict(_job_pieces([pk for is_frame, pk in keys if not is_frame], held_back, caller, with_machines))
    if any(is_frame for is_frame, _pk in keys):
        pieces.update(_frame_pieces([pk for is_frame, pk in keys if is_frame]))
    return count, [pieces[key] for key in keys if key in pieces]  # one deleted meanwhile is left out


def _firsts(kind, render_ids, rows, order):
    """``{render id: pk}``: the first of ``rows`` of each render (one query)."""
    first = Subquery(rows.order_by(*order).values('pk')[:1])
    found = queries.SOURCES[kind].model.objects.filter(pk__in=render_ids).order_by().values_list('pk', first)
    return {pk: piece for pk, piece in found if piece is not None}


def _first_shots(render_ids):
    rows = SequenceShot.objects.filter(submission=OuterRef('pk'), status=ShotStatus.ERROR).exclude(error_message='')
    chosen = _firsts(RenderKind.SEQUENCE, render_ids, rows, ('index',))
    return {pk: failure_line(name, message) for pk, name, message in SequenceShot.objects.filter(
        pk__in=chosen.values()).order_by().values_list('submission_id', 'name', 'error_message')}


def first_failures(kind, render_ids):
    """``{render id: "Frame 12: why"}``: the first failed piece of each render that says why (at most four queries)."""
    if kind == RenderKind.SEQUENCE:
        return _first_shots(render_ids)
    failed = _jobs(kind, OuterRef('pk')).filter(status=JobStatus.ERROR).exclude(error_message='')
    chosen = _firsts(kind, render_ids, failed, _IN_ORDER)
    column = queries.SOURCES[kind].column
    found = {}
    for job in Job.objects.filter(pk__in=chosen.values()).order_by().values(column, *NAME_FIELDS, 'error_message'):
        found[job[column]] = job['start_frame'], failure_line(piece_name(job), job['error_message'])
    if kind == RenderKind.ANIMATION:
        joins = _firsts(kind, render_ids, _failed_joins(OuterRef('pk')), ('frame_number',))
        for pk, number, message in AnimationFrame.objects.filter(pk__in=joins.values()).order_by().values_list(
                'animation_id', 'frame_number', 'error_message'):
            if pk not in found or number < found[pk][0]:
                found[pk] = number, failure_line(frame_name(number), message)
    return {pk: line for pk, (_frame, line) in found.items()}
