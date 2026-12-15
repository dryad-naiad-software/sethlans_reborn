# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Shared helpers for the smart pilot integration tests (UP-1 to UP-13).  Not a test module.

:func:`smart_worker` makes an eligible machine whose stored reading says
whether it measures shared memory (``gpu_memory.capabilities.shared``,
UP-10) and how big its card is (UP-2); :func:`lead_fits` stores a
reference-capable result of a machine (UP-3), and :func:`derived_of` finds
the reference-derived record the plan made (UP-6).
"""

from datetime import timedelta

from django.utils import timezone

from workers.models import UnrealMeasurement

from .machine_test_helpers import kinds_worker, pair_record
from .unreal_helpers import gpu_memory
from .unreal_pilot_helpers import KIND, pilots

LEAD_MB = 32607
SMALL_MB = 16384
AMD_MB = 20480
BIG_MB = 49152
SHARED_PEAK = 96


def smart_worker(worker, total_mb, *kinds, shared=True, name=None):
    """Make ``worker`` eligible with one card of ``total_mb`` MB per kind (``KIND`` by default).

    ``total_mb`` ``None`` stores no size for the card (UP-2: unknown); ``shared`` is its reader's UP-10 capability.
    """
    kinds = kinds or (KIND,)
    kinds_worker(worker, *kinds)
    reading = gpu_memory(*([total_mb] * len(kinds)))
    reading['capabilities']['shared'] = shared
    worker.gpu_memory = reading
    worker.save(update_fields=['gpu_memory', 'last_seen'])
    if name is not None:
        type(worker).objects.filter(pk=worker.pk).update(name=name)
        worker.refresh_from_db()
    return worker


def machine(make_worker_client, hostname, total_mb, *kinds, **options):
    """A token-authed machine of :func:`smart_worker`; ``(worker, client)``."""
    worker, client, _token = make_worker_client(hostname)
    return smart_worker(worker, total_mb, *kinds, **options), client


def lead_fits(asset, target_hash, worker, kind=KIND, peak=9000, total_mb=LEAD_MB, **fields):
    """A current ``fits`` result measured on its own machine that can be a reference (UP-3)."""
    values = {'shared_peak_mb': SHARED_PEAK, 'gpu_total_mb': total_mb, 'gpu_name': 'Example GPU'}
    values.update(fields)
    return pair_record(asset, target_hash, worker, kind, verdict='fits', peak=peak, **values)


def derived_of(asset, target_hash, worker, kind=KIND):
    """The pair's current record (the one the plan made)."""
    return UnrealMeasurement.objects.get(
        asset=asset, target_sha256=target_hash, worker=worker, card_kind=kind, current=True)


def pilot_workers(asset):
    """The target worker pks of the asset's pilots, sorted."""
    return sorted(pilot.target_worker_id for pilot in pilots(asset))


def set_clock(record, seconds_ago):
    """Move a record's ``created_at`` back (the wait clock of UP-5 step 4 starts there)."""
    UnrealMeasurement.objects.filter(pk=record.pk).update(created_at=timezone.now() - timedelta(seconds=seconds_ago))
