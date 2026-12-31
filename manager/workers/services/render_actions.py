# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What the caller can do with each render of a project now (#867), read without locks.

Every decision is a rule the action routes use themselves (``render_action_rules``, ``job_transitions``,
``tile_check``, ``animation_delete``, ``sequence_delete``).  The routes decide again under their locks, so
an action offered here can still be refused when something changed meanwhile.  No file is read here: a frame
or tile whose file has vanished from the disk is only noticed by the route.

``retry`` is also offered when tiles could not be joined, because ``requeue/`` renders the damaged ones again.
When every tile file turns out to be good, it answers 200 with ``requeued`` 0: joining again is what helps then.

A pause of the project or of the whole queue changes nothing here: it is no pause of the render itself.
"""

from collections import defaultdict
from dataclasses import dataclass

from django.db.models import Q

from .. import roles
from ..constants import Renderer
from ..constants_project_cards import RenderAction, RenderKind
from ..job_transitions import may_become
from ..models import Animation, AnimationFrame, AnimationFrameStatus, Job, JobStatus
from ..parent_status_rules import ASSEMBLY_FAILURE_PREFIXES, is_assembly_failure
from . import animation_delete, sequence_delete
from . import render_action_rules as rules
from .tile_check import lacking_frames


@dataclass(frozen=True)
class Caller:
    """Who asks: what of it the rules need."""

    is_admin: bool
    may_send_unreal: bool

    @classmethod
    def of(cls, user):
        return cls(is_admin=roles.is_admin(user), may_send_unreal=roles.may_send_unreal(user))


def _failed_joins():
    failed = Q()
    for prefix in ASSEMBLY_FAILURE_PREFIXES:
        failed |= Q(error_message__startswith=prefix)
    return failed


def _animation_repairs(rows, counts):
    """``(retry, retry_assembly)``: the ids of the animations in tiles that ``requeue/`` and ``retry-assembly/`` can help.

    A frame with a deleted tile cannot be repaired.  At most three queries per grid size among the animations
    with a failed or canceled tile or a failed frame.
    """
    by_grid = defaultdict(list)
    for row in rows:
        pieces, (*_, failed, canceled) = counts[row['pk']]
        if row['tiling_config'] != 'NONE' and (pieces.failed or pieces.canceled or failed or canceled):
            by_grid[row['tiling_config']].append(row['pk'])
    retry, join = set(), set()
    for grid, pks in by_grid.items():
        tiles_x, tiles_y = Animation(tiling_config=grid).get_tile_counts()
        lacking = lacking_frames(pks, tiles_x * tiles_y)
        broken = set(AnimationFrame.objects.filter(pk__in=lacking.values('pk')).order_by().values_list(
            'animation_id', flat=True).distinct())
        joins = AnimationFrame.objects.filter(_failed_joins(), animation__in=pks, status=AnimationFrameStatus.ERROR)
        whole = set(joins.exclude(pk__in=lacking.values('pk')).order_by().values_list('animation_id', flat=True).distinct())
        jobs = Job.objects.filter(rules.REQUEUEABLE, animation__in=pks).exclude(animation_frame__in=lacking.values('pk'))
        retry.update(jobs.order_by().values_list('animation_id', flat=True).distinct(), whole - broken)
        join.update(whole)
    return retry, join


def _of_pieces(pieces):
    """Pause and resume of an animation or tiled job: whether any piece would change."""
    return {RenderAction.PAUSE: pieces.ready, RenderAction.RESUME: pieces.held}


def _animations(rows, counts, caller):
    in_tiles, joins = _animation_repairs(rows, counts)
    building = animation_delete.with_a_build([row['pk'] for row in rows])
    for row in rows:
        pk = row['pk']
        pieces, (_, done, *_) = counts[pk]
        plain_retry = row['tiling_config'] == 'NONE' and (pieces.failed or pieces.canceled)
        yield pk, {
            **_of_pieces(pieces), RenderAction.RETRY: plain_retry or pk in in_tiles,
            RenderAction.RETRY_ASSEMBLY: caller.is_admin and pk in joins,
            RenderAction.DELETE: pk not in building, RenderAction.DOWNLOAD: done,
            RenderAction.PRIORITY: caller.is_admin or not rules.priority_is_admins(row['priority']),
        }


def _tiled_jobs(rows, counts, caller):
    for row in rows:
        pieces, (places, *_) = counts[row['pk']]
        whole = not rules.lacks_places(row['status'], pieces.total, places)
        join_failed = row['status'] == JobStatus.ERROR and is_assembly_failure(row['error_message'])
        yield row['pk'], {
            **_of_pieces(pieces),
            RenderAction.RETRY: whole and (pieces.failed or pieces.canceled or join_failed),
            RenderAction.RETRY_ASSEMBLY: caller.is_admin and whole and join_failed and pieces.done >= places,
            RenderAction.DELETE: True, RenderAction.DOWNLOAD: _has_file(row),
            RenderAction.PRIORITY: caller.is_admin or not rules.priority_is_admins(row['priority']),
        }


def _single_jobs(rows, _counts, caller):
    for row in rows:
        allowed = caller.may_send_unreal or row['renderer'] != Renderer.UNREAL
        yield row['pk'], {
            RenderAction.PAUSE: rules.job_pause_refusal(row['status'], row['is_paused']) is None,
            RenderAction.RESUME: allowed and row['is_paused'],
            RenderAction.CANCEL: may_become(row['status'], JobStatus.CANCELED),
            RenderAction.RETRY: allowed and may_become(row['status'], JobStatus.QUEUED),
            RenderAction.DELETE: True, RenderAction.DOWNLOAD: _has_file(row),
            RenderAction.PRIORITY: allowed and (caller.is_admin or not rules.priority_is_admins(row['priority'])),
        }


def _versions(rows, counts, caller):
    building = sequence_delete.with_a_build([row['pk'] for row in rows])
    for row in rows:
        pieces, (_, done, failed, canceled) = counts[row['pk']]
        runs = pieces.running + pieces.sound_runs
        again = (failed or canceled) and (pieces.failed or pieces.canceled)  # a shot, and a piece to render again
        yield row['pk'], {
            RenderAction.CANCEL: not rules.nothing_to_cancel(
                row['status'], runs + pieces.ready + pieces.held + pieces.sound_waits),
            RenderAction.RETRY: caller.may_send_unreal and again and not rules.version_canceled(
                row['status'], row['cancel_requested']),
            RenderAction.DELETE: not runs and row['pk'] not in building, RenderAction.DOWNLOAD: done,
            RenderAction.PRIORITY: caller.may_send_unreal and (
                caller.is_admin or not rules.priority_is_admins(row['priority'])),
        }


def _has_file(row):
    return row['status'] == JobStatus.DONE and row['output_file']


_OF_KIND = {
    RenderKind.ANIMATION: _animations, RenderKind.TILED: _tiled_jobs, RenderKind.SINGLE: _single_jobs,
    RenderKind.SEQUENCE: _versions,
}


def actions_of(kind, rows, counts, caller):
    """``{render id: [RenderAction]}`` of the ``rows`` of one kind; ``counts`` come from ``project_cards.count_renders``."""
    return {pk: [action for action in RenderAction if possible.get(action)]
            for pk, possible in _OF_KIND[kind](rows, counts, caller)}
