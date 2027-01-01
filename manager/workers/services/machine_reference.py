# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Reference-derived results (smart pilot UP-3, UP-6, UP-7; per-machine memory
test results, FR-MT-P-1).

A pair whose card is big enough for another same-vendor machine's measured
peak (the **reference** R) gets a record of its own with
``verdict_source='reference'`` and no pilot: R's figures, the pair's own
card size, no driver and ``baseline_used_mb = 0`` (its job-peak line is the
result peak against its own card's 93% line).  The worker's spill check
guards it at render time (FR-MT-S-3).

:func:`valid_q` is the one read-side validity condition: a reference-derived
record counts only while its reference is current, ``fits`` and not stale.
Every reader of a fits record uses it, so nothing is written to other
workers' records when R changes.

:func:`derive_from_reference` runs under the memory-test lock order (every Worker row,
then R and the pair's current records together by pk, as
``machine_coverage.derive``); it re-checks R and the size rule under them and
creates nothing when R changed, so the caller makes a pilot.
"""

import logging

from django.db.models import Q
from django.utils import timezone

from ..models import UnrealMeasurement
from ..models.unreal_measurement import SOURCE_REFERENCE as REFERENCE
from .row_locks import lock_own_rows

logger = logging.getLogger(__name__)

_FITS = 'fits'
# What a reference-derived record never copies from R (UP-6).
_OWN_FIELDS = frozenset({'driver_version', 'worker_hostname', 'gpu_index', 'gpu_name', 'gpu_total_mb',
                         'baseline_used_mb', 'lower_bound_mb'})


def valid_q(prefix=''):
    """UP-7: the records usable by a reader of fits records (or those reached through ``prefix``).

    Any record that is not reference-derived, or one whose reference is current, ``fits`` and not stale.
    A reference-derived record with no reference (it was deleted) is never valid.
    """
    return ~Q(**{f'{prefix}verdict_source': REFERENCE}) | Q(**{
        f'{prefix}reference__current': True, f'{prefix}reference__verdict': _FITS,
        f'{prefix}reference__stale_reason': '',
    })


def result_peak(record):
    """The result peak: ``max(peak_mb, job_peak_max_mb or 0)`` of a record (an object or a values row)."""
    get = record.get if isinstance(record, dict) else lambda name: getattr(record, name)
    return max(get('peak_mb') or 0, get('job_peak_max_mb') or 0)


def fits_share(peak, size, percent):
    """UP-5 step 2: the peak is under ``percent`` % of the card size."""
    return peak * 100 < percent * size


def _own_fields(worker, card):
    """The fields of the pair's own card (UP-6): ``gpu_index``, ``gpu_name``, ``gpu_total_mb``."""
    gpu, stored = card
    return {
        'worker_hostname': worker.hostname, 'gpu_index': gpu.get('index'),
        'gpu_name': stored.get('name') or gpu.get('name') or '', 'gpu_total_mb': gpu.get('total_mb'),
    }


def derive_from_reference(reference_pk, key, pair, card, percent):
    """Create the pair's reference-derived record from R (``reference_pk``); ``None`` when R changed.

    ``key`` is ``(locked project, asset, target)``; ``pair`` is ``(worker, card kind)``; ``card`` is
    ``unreal_machine.pair_card(worker, kind)`` (the stored GPU reading and card of the pair).  Runs
    under the caller's ``lock_project``; takes ``lock_workers()`` itself (a no-op when already held).
    """
    # Both import renderers that import valid_q from this module.
    from .machine_coverage import COPIED_FIELDS
    from .worker_locks import lock_workers
    project, asset, target = key
    worker, kind = pair
    locked_workers = lock_workers()
    if worker.pk not in locked_workers:
        return None
    target_hash = target.sha256()
    current = Q(asset=asset, overrides_sha256=project.unreal_overrides_sha256, target_sha256=target_hash,
                worker_id=worker.pk, card_kind=kind, current=True)
    locked = {row.pk: row for row in lock_own_rows(
        UnrealMeasurement.objects.filter(current | Q(pk=reference_pk))).order_by('pk')}
    fresh = locked.pop(reference_pk, None)
    size = card[0].get('total_mb')
    # R is another locked worker's record on a card at least as big as the pair's (UP-5 step 2).
    if (fresh is None or not fresh.current or fresh.verdict != _FITS or fresh.stale_reason
            or fresh.verdict_source == REFERENCE or fresh.shared_peak_mb is None or not size
            or fresh.worker_id is None or fresh.worker_id == worker.pk or fresh.worker_id not in locked_workers
            or (fresh.gpu_total_mb or 0) < size or not fits_share(result_peak(fresh), size, percent)):
        return None
    if locked:
        UnrealMeasurement.objects.filter(pk__in=sorted(locked)).update(current=False)
    figures = {field: getattr(fresh, field) for field in COPIED_FIELDS if field not in _OWN_FIELDS}
    derived = UnrealMeasurement.objects.create(
        project=project, asset=asset, overrides_sha256=project.unreal_overrides_sha256,
        target_sha256=target_hash, created_at=timezone.now(), engine_build=target.engine_build,
        map=target.map, sequence=target.sequence, preset=target.preset, worker=worker, card_kind=kind,
        current=True, verdict_source=REFERENCE, reference=fresh, base_target_sha256=target.base_sha256(),
        shots_total=fresh.shots_total, shots_tested=fresh.shots_tested,  # the same key, so the same shots (#841)
        driver_version='', baseline_used_mb=0, lower_bound_mb=None, **_own_fields(worker, card), **figures,
    )
    logger.info(
        "Unreal project %s: result %s of worker %s, card kind %s is the reference of worker %s, card kind %s "
        "for target %s %s %s %s (record %s).", project.pk, fresh.pk, fresh.worker_hostname, fresh.card_kind,
        worker.name, kind, target.map, target.sequence, target.preset, target.engine_build, derived.pk,
    )
    return derived
