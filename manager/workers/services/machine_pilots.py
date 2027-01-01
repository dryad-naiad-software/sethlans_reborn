# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Creating one pair's memory test: its new current record and its targeted
pilot job (Unreal per-machine memory test, FR-MT-R-5).

The locks are the caller's (``services/machine_tests.py``): ``lock_project``,
then every Worker row (``lock_workers``), then here the pair's current
records by pk.
"""

import logging

from django.db.models import Min
from django.utils import timezone

from ..constants import PILOT_NAME_PREFIX, JobPriority, RenderDevice, UnrealKind
from ..constants_sequence import CARD_KIND_KEY, FORCE_STREAMING_KEY
from ..models import Job, JobStatus, UnrealMeasurement
from ..renderers.unreal_settings import MAP, OUTPUT_FORMAT, PRESET, SEQUENCE
from .row_locks import lock_own_rows
from .streaming_retry import next_test_streams
from .worker_locks import lock_workers

logger = logging.getLogger(__name__)

# What a second test's record keeps of the first until its own result is stored (#732).
_KEPT_FIELDS = ('gpu_name', 'gpu_total_mb', 'lower_bound_mb', 'driver_version')


def _queue_position(asset, target_hash, now):
    """``min(now, oldest QUEUED normal job of the key)`` by ``queued_at`` (FR-PM-2 queue position, RT-11)."""
    oldest = Job.objects.filter(
        asset=asset, unreal_kind=UnrealKind.RENDER, status=JobStatus.QUEUED,
        unreal_target_sha256=target_hash,
    ).aggregate(oldest=Min('queued_at'))['oldest']
    return min(now, oldest) if oldest is not None else now


def _make_current(project, asset, target_hash, worker, card_kind):
    """With every Worker row locked, lock the pair's current records by pk and clear their ``current``.

    Returns the locked records as they were, or ``None`` when the worker row is gone.
    """
    if worker.pk not in lock_workers():
        return None
    pair = UnrealMeasurement.objects.filter(
        asset=asset, overrides_sha256=project.unreal_overrides_sha256, target_sha256=target_hash,
        worker=worker, card_kind=card_kind, current=True,
    )
    old = list(lock_own_rows(pair).order_by('pk'))
    if old:
        UnrealMeasurement.objects.filter(pk__in=[row.pk for row in old]).update(current=False)
    return old


def create_pilot(project, asset, target, *, worker, card_kind, reason, frame=0, remeasure=False,
                 allow_streaming=True):
    """Insert the pair's new current record and its targeted pilot job (FR-MT-R-5).

    Runs in the caller's locked transaction (``lock_project``).  The
    record first (its pk names the job), then the job, then the record's
    ``pilot_job``.  A sequence target's resolution, shot set, draft and
    frames go into the pilot's ``render_settings`` (FR-SR-1), so its
    key equals its pieces' key; ``unreal.card_kind`` names the card kind
    it measures.  Returns ``None`` when the worker row was gone when the
    Worker rows were locked.

    The record also says how many of the target's shots the test sees (#841): above the limit of
    pilot frames only some of them, without shots neither number.

    The pilot renders with texture streaming on (#732) when the locked record it replaces asks for that
    (``streaming_retry.next_test_streams``) and the request allows it.  Such a record starts with the first
    test's card, driver and lower bound, which count when this test ends without a verdict.
    """
    now = timezone.now()
    target_hash = target.sha256()
    replaced = _make_current(project, asset, target_hash, worker, card_kind)
    if replaced is None:
        return None
    first = next((row for row in replaced if allow_streaming and next_test_streams(row)), None)
    ranges = target.rendered_ranges()
    kept = {} if first is None else {field: getattr(first, field) for field in _KEPT_FIELDS}
    record = UnrealMeasurement.objects.create(
        project=project, asset=asset, overrides_sha256=project.unreal_overrides_sha256,
        target_sha256=target_hash, created_at=now, engine_build=target.engine_build,
        map=target.map, sequence=target.sequence, preset=target.preset, remeasure=remeasure,
        worker=worker, worker_hostname=worker.hostname, card_kind=card_kind, current=True,
        base_target_sha256=target.base_sha256(), measured_ranges=ranges,
        shots_total=None if ranges is None else len(target.measured_ranges),
        shots_tested=None if ranges is None else len(ranges),
        streaming_forced=first is not None, **kept,
    )
    name = f"{PILOT_NAME_PREFIX}{record.pk}"
    frame = target.pilot_frame(frame)
    position = _queue_position(asset, target_hash, now)
    pilot = Job.objects.create(
        name=name, asset=asset, output_file_pattern=f"//sethlans_pilot/{name}.png",
        engine_build=target.engine_build, unreal_kind=UnrealKind.PILOT, target_worker=worker,
        render_device=RenderDevice.GPU, start_frame=frame, end_frame=frame,
        render_settings={MAP: target.map, SEQUENCE: target.sequence, PRESET: target.preset,
                         OUTPUT_FORMAT: 'PNG', **target.pilot_settings(), CARD_KIND_KEY: card_kind,
                         **({} if first is None else {FORCE_STREAMING_KEY: True})},
        status=JobStatus.QUEUED, submitted_at=position, queued_at=position, priority=JobPriority.URGENT,
    )
    UnrealMeasurement.objects.filter(pk=record.pk).update(pilot_job=pilot)
    record.pilot_job = pilot
    logger.info(
        "Created pilot job %s for Unreal project %s on worker %s, card kind %s (asset %s, target %s %s %s %s, "
        "reason %s, texture streaming %s).", pilot.pk, project.pk, worker.name, card_kind, asset.pk, target.map,
        target.sequence, target.preset, target.engine_build, reason, 'unchanged' if first is None else 'on',
    )
    return record
