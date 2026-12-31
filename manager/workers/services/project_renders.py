# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The list of a project's renders (#867): the card's fields (``project_cards``) and what the page adds to them.

The current render of the card comes first, then the newest by submission.  Read-only; the number of queries
depends on the kinds of render on the page, never on how many renders or jobs there are.
"""

from collections import defaultdict

from django.db.models import F, Min

from .. import tiling
from ..constants import Renderer, RenderSettings, UnrealKind
from ..constants_project_cards import RenderKind, RenderState, RenderVideos
from ..constants_sequence import FINAL_SEQUENCE_STATUSES, RESOLUTION_KEY
from ..constants_video import VideoStatus
from ..models import AnimationVideo, Job, JobStatus
from . import project_card_queries as queries
from .project_cards import ENDED, queue_is_paused, shown_renders
from .render_actions import actions_of
from .render_pieces import first_failures

PIECE_DELETED = "A part of this render was deleted, so it cannot be finished; create it again."
_COMMON = ('submitted_at', 'priority', 'error_message')
_SCENE_SIZE = {f'scene_{name}': F(f'asset__scene_info__resolution_{name}') for name in ('x', 'y', 'percentage')}
_COLUMNS = {
    RenderKind.ANIMATION: ((*_COMMON, 'render_settings', 'total_render_time_seconds'), _SCENE_SIZE),
    RenderKind.TILED: ((*_COMMON, 'render_settings', 'total_render_time_seconds', 'final_resolution_x',
                        'final_resolution_y', 'output_file'), {}),
    RenderKind.SINGLE: ((*_COMMON, 'render_settings', 'render_time_seconds', 'started_at', 'renderer', 'output_file'),
                        {**_SCENE_SIZE, 'machine': F('assigned_worker__name')}),
    RenderKind.SEQUENCE: ((*_COMMON, 'total_render_time_seconds', 'resolution_x', 'resolution_y', 'cancel_requested',
                           'video_settings', 'video_status', 'video_error'),
                          {'preset_size': F('discovery__preset_facts__resolution')}),
}


def _newest(project_id, limit):
    """``(count, [(kind, id)])``: how many renders the project has, and its newest ones (two queries per kind)."""
    count, found = 0, []
    for kind, source in queries.SOURCES.items():
        rows = queries.renders(kind).filter(**{source.project: project_id})
        count += rows.count()
        newest = rows.order_by('-submitted_at', '-pk').values_list('submitted_at', 'pk')[:limit]
        found += [(submitted_at, kind, pk) for submitted_at, pk in newest]
    found.sort(key=lambda item: item[0], reverse=True)  # stable: the same order every time
    return count, [(kind, pk) for _submitted_at, kind, pk in found[:limit]]


def _page(project_id, limit, queue_paused):
    count, keys = _newest(project_id, limit)
    current = queries.current_renders([project_id], queue_paused).get(project_id)
    if current is not None:
        first = (current[0], current[1]['pk'])
        keys = [first, *(key for key in keys if key != first)][:limit]
    return count, keys


def _rows(keys, queue_paused):
    """``{(kind, id): (kind, row)}`` in the order of ``keys``; a render deleted meanwhile is left out."""
    pks = defaultdict(list)
    for kind, pk in keys:
        pks[kind].append(pk)
    found = {}
    for kind, wanted in pks.items():
        names, expressions = _COLUMNS[kind]
        for row in queries.render_rows(kind, wanted, queue_paused, names, expressions):
            found[kind, row['pk']] = kind, row
    return {key: found[key] for key in keys if key in found}


def _starts(kind, pks):
    """``{render id: when its first piece started}`` (one query)."""
    column = queries.SOURCES[kind].column
    rows = Job.objects.filter(unreal_kind=UnrealKind.RENDER, **{f'{column}__in': pks}).order_by()
    return dict(rows.values_list(column).annotate(start=Min('started_at')))


def _machines(kind, pks):
    """``{render id: names of the machines that rendered or render its pieces}`` (one query)."""
    column, names = queries.SOURCES[kind].column, defaultdict(list)
    rows = Job.objects.filter(
        unreal_kind=UnrealKind.RENDER, assigned_worker__isnull=False, **{f'{column}__in': pks},
    ).order_by('assigned_worker__name').values_list(column, 'assigned_worker__name').distinct()
    for pk, name in rows:
        names[pk].append(name)
    return names


def _video_state(status):
    if status == VideoStatus.DONE:
        return RenderVideos.READY
    return RenderVideos.FAILED if status == VideoStatus.ERROR else RenderVideos.BUILDING


def _animation_videos(pks):
    """``{animation id: (RenderVideos, why it failed)}``: the newest video, or any one that is not there yet."""
    videos = {}
    for pk, status, error in AnimationVideo.objects.filter(animation__in=pks).order_by('pk').values_list(
            'animation_id', 'status', 'error'):
        if videos.get(pk, (None,))[0] != RenderVideos.BUILDING:
            videos[pk] = _video_state(status), error
    return videos


def _animation_video(row, videos):
    """``videos[id]``; the video of a canceled animation is not made unless the animation is taken up again."""
    state, error = videos.get(row['pk'], (RenderVideos.NONE, ''))
    never = row['status'] == JobStatus.CANCELED and state == RenderVideos.BUILDING
    return (RenderVideos.NONE, '') if never else (state, error)


def _version_video(row):
    if row['video_settings'] is None or (row['video_status'] is None and row['status'] in FINAL_SEQUENCE_STATUSES):
        return RenderVideos.NONE, ''
    return _video_state(row['video_status']), row['video_error']


def _stored_size(value):
    """``value`` as ``(width, height)`` when it is a list of two positive whole numbers, else ``None``."""
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    return tuple(value) if all(type(side) is int and side > 0 for side in value) else None  # True is no size


def _size(kind, row):
    """``(width, height)`` of the pictures, or ``None`` when nothing usable says it.

    Render settings are free-form: a value of an odd type gives ``None``, never an error.
    """
    if kind == RenderKind.SEQUENCE:
        return _stored_size((row['resolution_x'], row['resolution_y']) if row['resolution_x'] else row['preset_size'])
    settings = row['render_settings'] if isinstance(row['render_settings'], dict) else {}
    if kind == RenderKind.TILED:
        width, height = row['final_resolution_x'], row['final_resolution_y']
    elif row.get('renderer') == Renderer.UNREAL and RESOLUTION_KEY in settings:
        return _stored_size(settings[RESOLUTION_KEY])
    else:
        width = settings.get(RenderSettings.RESOLUTION_X, row['scene_x'])
        height = settings.get(RenderSettings.RESOLUTION_Y, row['scene_y'])
        if row['scene_percentage'] is not None:
            settings = {RenderSettings.RESOLUTION_PERCENTAGE: row['scene_percentage'], **settings}
    try:
        return _stored_size(tiling.tiled_render_size(width, height, settings))  # a side can round down to 0
    except ValueError:
        return None


def _open_failures(kind, renders, counted):
    """``{render id: line}``: what failed already in the renders that still go on (#875)."""
    if kind == RenderKind.SINGLE:
        return {}
    return first_failures(kind, [
        pk for pk, (pieces, (_total, _done, failed, _canceled)) in counted.items()
        if renders[kind, pk]['state'] not in ENDED and (pieces.failed or failed)])


def _reason(row, render, video):
    """Why the render failed, else why its video did, else ``None``."""
    if render['state'] == RenderState.FAILED:
        still_open = row['status'] in (JobStatus.QUEUED, JobStatus.RENDERING)
        return PIECE_DELETED if still_open else row['error_message'] or None
    state, error = video
    return (error or None) if state == RenderVideos.FAILED else None


def _more_of(kind, rows, with_machines):
    """``{render id: {'started_at', 'render_time_seconds', 'machines', video}}`` of the rows of one kind."""
    pks = [row['pk'] for row in rows]
    if kind == RenderKind.SINGLE:
        return {row['pk']: {
            'started_at': row['started_at'], 'video': (RenderVideos.NONE, ''),
            # A job that waits again may still hold the time of its last try.
            'render_time_seconds': row['render_time_seconds'] if row['status'] == JobStatus.DONE else None,
            'machines': [row['machine']] if row['machine'] else [],
        } for row in rows}
    starts, machines = _starts(kind, pks), _machines(kind, pks) if with_machines else {}
    videos = {}
    if kind == RenderKind.ANIMATION:
        found = _animation_videos(pks)
        videos = {row['pk']: _animation_video(row, found) for row in rows}
    if kind == RenderKind.SEQUENCE:
        videos = {row['pk']: _version_video(row) for row in rows}
    return {row['pk']: {
        'started_at': starts.get(row['pk']), 'render_time_seconds': row['total_render_time_seconds'] or None,
        'machines': machines.get(row['pk'], []), 'video': videos.get(row['pk'], (RenderVideos.NONE, '')),
    } for row in rows}


def renders_of(project, limit, caller, with_machines):
    """``(count, [render])``: the project's renders for ``caller``, at most ``limit``, the current one first.

    A render has the fields of ``ProjectRenderSerializer``; ``machines`` is ``None`` unless ``with_machines``.
    """
    queue_paused = queue_is_paused()
    count, keys = _page(project.pk, limit, queue_paused)
    chosen = _rows(keys, queue_paused)
    renders, counts = shown_renders(chosen, dict.fromkeys(chosen, queue_paused or project.is_paused))
    for kind, counted in counts.items():
        rows = [row for of_kind, row in chosen.values() if of_kind == kind]
        more, actions = _more_of(kind, rows, with_machines), actions_of(kind, rows, counted, caller)
        open_failures = _open_failures(kind, renders, counted)
        for row in rows:
            render, facts = renders[kind, row['pk']], more[row['pk']]
            render.update(
                submitted_at=row['submitted_at'], started_at=facts['started_at'], priority=row['priority'],
                render_time_seconds=facts['render_time_seconds'], size=_size(kind, row),
                machines=facts['machines'] if with_machines else None, videos=facts['video'][0],
                actions=actions[row['pk']], reason=_reason(row, render, facts['video']),
                first_failure=open_failures.get(row['pk']))
    return count, list(renders.values())
