# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The tail rule of the Blender poll (TL-1..TL-6): a slow device does not take the last jobs of a group.

Near the end of an animation or a tiled job, a slow machine that claims the last frame makes the whole
group wait for it.  When a worker polls with ``free_devices`` and the device it would use is more than
:data:`TAIL_SLOWER_RATIO` times slower than the fastest available device of its class, the poll leaves out
the Cycles jobs of every group that is nearly finished (no more unfinished jobs than fast devices) and
has started a job recently.  A soft rule: the claim does not re-check it (TL-5).
"""

from datetime import timedelta

from django.db.models import Avg, Count, Max, Min, Q
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from ..card_keys import is_card_key
from ..constants import RenderDevice, RenderEngine, Renderer
from ..models import Job, JobStatus
from ..services.farm_speeds import CLASS_CPU, CLASS_GPU, CPU_KEY, combined_figure, device_class, farm_speeds
from ..worker_states import available_q

TAIL_SLOWER_RATIO = 2.0
MAX_FREE_DEVICES = 17
MIN_HOLD_SECONDS = 600
GROUP_COLUMNS = ('animation_id', 'tiled_job_id')
_DEVICES = (RenderDevice.GPU, RenderDevice.CPU, RenderDevice.ANY)


def _valid_entry(entry):
    return entry == CPU_KEY or (bool(entry) and all(is_card_key(part) for part in entry.split('+')))


def parse_free_devices(params):
    """The poll's ``free_devices`` as a list, or ``None`` when absent (TL-2).

    An empty value holds nothing; duplicates are accepted.

    Raises ``ValidationError`` (400) for more than 17 entries or an entry that is not ``cpu``, a card key
    or card keys joined by ``+``.
    """
    param = params.get('free_devices')
    if param is None:
        return None
    entries = [part.strip() for part in param.split(',') if part.strip()]
    if len(entries) > MAX_FREE_DEVICES:
        raise ValidationError(f"Maximum {MAX_FREE_DEVICES} free devices allowed.")
    for entry in entries:
        if not _valid_entry(entry):
            raise ValidationError(f"Invalid free_devices entry: {entry}")
    return entries


def poll_device(render_device, free_devices):
    """The first free device a job with ``render_device`` can use (GPU: a card entry; CPU: ``cpu``; ANY: the first)."""
    for entry in free_devices:
        if render_device == RenderDevice.ANY or (entry == CPU_KEY) == (render_device == RenderDevice.CPU):
            return entry
    return None


def own_figure(device, seconds_by_key):
    """The polling worker's own figure for ``device``: a row, or a ``+`` slot's combined figure; ``None`` if unknown."""
    if '+' in device:
        return combined_figure(seconds_by_key, device.split('+'))
    return seconds_by_key.get(device)


def _fast_count(speeds, render_device):
    """How many devices of the job's class(es) are fast: at most ``TAIL_SLOWER_RATIO`` x their class's fastest."""
    classes = {RenderDevice.GPU: (CLASS_GPU,), RenderDevice.CPU: (CLASS_CPU,)}.get(render_device, (CLASS_GPU, CLASS_CPU))
    fastest = speeds['slot_fastest']
    return sum(1 for _worker, _key, kind, seconds in speeds['entries']
               if kind in classes and seconds <= TAIL_SLOWER_RATIO * fastest[kind])


def slow_devices(speeds, worker, free_devices):
    """``{render_device: fast device count}`` for the job kinds whose poll device is slow (TL-3, TL-4)."""
    own = speeds['devices'].get(worker.pk, {})
    slow = {}
    for render_device in _DEVICES:
        device = poll_device(render_device, free_devices)
        figure = own_figure(device, own) if device else None
        if figure is None:
            continue
        kind = device_class(device)
        fastest = speeds['slot_fastest'].get(kind)
        if fastest is not None and figure > TAIL_SLOWER_RATIO * fastest:
            slow[render_device] = _fast_count(speeds, render_device)
    return slow


def group_stats(column):
    """One grouped query over the groups with a QUEUED Cycles job (TL-6): counts, last start, average DONE time."""
    queued = Job.objects.filter(
        renderer=Renderer.BLENDER, render_engine=RenderEngine.CYCLES, status=JobStatus.QUEUED,
        **{f'{column}__isnull': False},
    ).values(column)

    def queued_on(device):
        return Count('pk', filter=Q(status=JobStatus.QUEUED, render_engine=RenderEngine.CYCLES, render_device=device))
    return Job.objects.filter(**{f'{column}__in': queued}).order_by().values(column).annotate(
        unfinished=Count('pk', filter=Q(status__in=(JobStatus.QUEUED, JobStatus.RENDERING))),
        last_start=Max('started_at'), first_queued=Min('queued_at'),
        avg_done=Avg('render_time_seconds', filter=Q(status=JobStatus.DONE)),
        queued_gpu=queued_on(RenderDevice.GPU), queued_cpu=queued_on(RenderDevice.CPU),
        queued_any=queued_on(RenderDevice.ANY),
    )


def held_groups(column, slow, now):
    """``{render_device: [group id]}`` held for the slow job kinds (TL-4), worked out in Python."""
    held = {device: [] for device in slow}
    for stats in group_stats(column):
        anchor = stats['last_start'] or stats['first_queued']  # a group not started yet: from when it was queued
        if anchor is None:
            continue
        window = max(MIN_HOLD_SECONDS, 2 * (stats['avg_done'] or 0))
        if now - anchor > timedelta(seconds=window):
            continue
        for device, fast in slow.items():
            if stats[f'queued_{device.lower()}'] and stats['unfinished'] <= fast:
                held[device].append(stats[column])
    return held


def tail_exclusion_q(params, worker, now=None):
    """The ``Q`` that leaves the held Cycles jobs out of a worker poll; an empty ``Q`` holds nothing (TL-1..TL-6).

    Applies only to a worker poll with ``free_devices``.  Queries: one ``farm_speeds`` query; when some
    poll device is slow and has a figure, one grouped query per group kind (:data:`GROUP_COLUMNS`); none
    more when the poll device is fast or has no figure.  The exclusion is a negated ``Q`` per slow
    ``render_device`` and group column, so a job with a null group column is kept (Django adds the
    ``IS NOT NULL`` guard under ``NOT``).
    """
    free_devices = parse_free_devices(params)
    if worker is None or not free_devices:
        return Q()
    now = now or timezone.now()
    speeds = farm_speeds(available_q(now, 'worker__') | Q(worker=worker), light=True)
    slow = slow_devices(speeds, worker, free_devices)
    exclusion = Q()
    if not slow:
        return exclusion
    for column in GROUP_COLUMNS:
        for device, ids in held_groups(column, slow, now).items():
            if ids:
                exclusion &= ~Q(render_engine=RenderEngine.CYCLES, render_device=device, **{f'{column}__in': ids})
    return exclusion
