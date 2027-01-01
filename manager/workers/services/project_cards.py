# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What a project card shows (#859): the current render, the number of renders and the last activity.

:func:`cards_of` answers for all projects of a response at once, with a number of queries that depends on
the kinds of render it meets, never on how many projects or jobs there are.  Read-only.  Nothing in a card
names a machine or a graphics card.
"""

from collections import defaultdict
from dataclasses import replace

from ..constants_project_cards import UNIT_OF_KIND, RenderKind, RenderState
from ..constants_sequence import SequenceStatus
from ..job_cap import frame_count
from ..models import JobStatus, QueueSetting
from . import project_card_queries as queries
from .project_card_pictures import piece_pictures, project_pictures
from .project_card_rules import Pieces, render_state
from .render_estimates import seconds_left_of

ENDED = (RenderState.DONE, RenderState.FAILED, RenderState.CANCELED)


def single_pieces(row):
    """The ``Pieces`` of one job by itself."""
    waits = row['status'] == JobStatus.QUEUED
    return Pieces(
        running=row['status'] == JobStatus.RENDERING, ready=waits and not row['is_paused'],
        held=waits and row['is_paused'], done=int(row['status'] == JobStatus.DONE),
        failed=int(row['status'] == JobStatus.ERROR), canceled=int(row['status'] == JobStatus.CANCELED))


def _by_kind(chosen):
    rows = defaultdict(list)
    for kind, row in chosen.values():
        rows[kind].append(row)
    return rows


def count_renders(kind, rows):
    """``{render id: (Pieces, (total, done, failed, canceled))}`` of the chosen renders of one kind."""
    if kind == RenderKind.SINGLE:
        pieces = {row['pk']: single_pieces(row) for row in rows}
    else:
        pieces = queries.piece_counts(queries.SOURCES[kind].column, [row['pk'] for row in rows])
    if kind == RenderKind.SEQUENCE:
        shots = queries.shot_counts([row['pk'] for row in rows])
        return {row['pk']: (pieces.get(row['pk'], Pieces()), shots.get(row['pk'], (0, 0, 0, 0))) for row in rows}
    in_tiles = [row['pk'] for row in rows if row.get('tiling_config', 'NONE') != 'NONE']
    frames = queries.frame_counts(in_tiles) if in_tiles else {}
    counts = {}
    for row in rows:
        own = pieces.get(row['pk'], Pieces())
        parts = frames.get(row['pk'], (0, 0, 0)) if row['pk'] in in_tiles else (own.done, own.failed, own.canceled)
        counts[row['pk']] = own, (_total(kind, row), *parts)
    return counts


def _total(kind, row):
    if kind == RenderKind.ANIMATION:
        return frame_count(row['start_frame'], row['end_frame'], row['frame_step'])
    return row['tile_count_x'] * row['tile_count_y'] if kind == RenderKind.TILED else 1


def _on_hold(row):
    """Whether its version stopped graphics cards and waits for an admin (#785); reading the shots goes on."""
    return row.get(queries.HELD_SINCE) is not None and row['status'] != SequenceStatus.DISCOVERING


def _render(kind, row, counted, held_back):
    pieces, (total, done, failed, canceled) = counted
    pieces = replace(pieces, failed=failed, canceled=canceled)  # frames and shots, not jobs, say how it ended
    state = render_state(row['status'], pieces, held_back or _on_hold(row), row.get('video_open', False))
    if row['group'] == 2 and row['status'] in (JobStatus.QUEUED, JobStatus.RENDERING):
        state = RenderState.FAILED  # a piece was deleted before #862: nothing could finish it
    return {
        'kind': kind, 'id': str(row['pk']), 'name': row['name'], 'state': state, 'done': done, 'total': total,
        'failed': failed, 'unit': UNIT_OF_KIND[kind], 'thumbnail': row.get('thumbnail') or None,
        'estimated_seconds_left': None, 'finished_at': row['completed_at'] if state in ENDED else None,
    }


def _add_estimates(chosen, renders):
    rendering = defaultdict(dict)
    for key, (kind, row) in chosen.items():
        if renders[key]['state'] == RenderState.RENDERING and queries.SOURCES[kind].column:
            rendering[kind][row['pk']] = renders[key]
    for kind, by_id in rendering.items():
        for pk, seconds in seconds_left_of(queries.SOURCES[kind].column, list(by_id)).items():
            by_id[pk]['estimated_seconds_left'] = seconds


def _add_pictures(chosen, renders):
    for wanted in (RenderKind.ANIMATION, RenderKind.SEQUENCE):
        bare = {row['pk']: key for key, (kind, row) in chosen.items()
                if kind == wanted and not renders[key]['thumbnail']}
        for pk, name in (piece_pictures(wanted, list(bare)) if bare else {}).items():
            renders[bare[pk]]['thumbnail'] = name


def shown_renders(chosen, held_back):
    """``({key: render}, {kind: {render id: counts}})`` of the ``chosen`` renders, ``{key: (kind, row)}``.

    A row is one of ``render_rows``; ``held_back``: ``{key: whether its project or the queue is paused}``.
    A render is a dict with the fields of ``CurrentRenderSerializer`` and its own picture or none; its counts
    are ``(Pieces, (total, done, failed, canceled))``.
    """
    counts = {kind: count_renders(kind, rows) for kind, rows in _by_kind(chosen).items()}
    renders = {key: _render(kind, row, counts[kind][row['pk']], held_back[key]) for key, (kind, row) in chosen.items()}
    _add_estimates(chosen, renders)
    _add_pictures(chosen, renders)
    return renders, counts


def queue_is_paused():
    return QueueSetting.objects.filter(queue_paused=True).exists()


def _renders_of(projects):
    queue_paused = queue_is_paused()
    held_back = {project.pk: queue_paused or project.is_paused for project in projects}
    renders, _counts = shown_renders(queries.current_renders(list(held_back), queue_paused), held_back)
    without = [project_id for project_id, render in renders.items() if not render['thumbnail']]
    for project_id, name in (project_pictures(without) if without else {}).items():
        renders[project_id]['thumbnail'] = name
    return renders


def cards_of(projects):
    """``{project id: {'current_render', 'renders_total', 'last_activity'}}`` of ``projects``.

    Each needs its ``pk``, ``is_paused`` and ``created_at``.  ``current_render`` is ``None`` or a dict with
    the fields of ``CurrentRenderSerializer``; its ``thumbnail`` is a storage name.
    """
    projects = list(projects)
    if not projects:
        return {}
    activity = queries.activity([project.pk for project in projects])
    with_renders = [project for project in projects if activity.get(project.pk, (0,))[0]]
    renders = _renders_of(with_renders) if with_renders else {}
    cards = {}
    for project in projects:
        total, times = activity.get(project.pk, (0, []))
        cards[project.pk] = {
            'current_render': renders.get(project.pk), 'renders_total': total,
            'last_activity': max([project.created_at, *times]),
        }
    return cards
