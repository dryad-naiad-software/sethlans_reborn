# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The machine list and the routing note's memory part of a measurement key
(Unreal per-machine memory test, FR-MT-U-1, FR-MT-U-2, NF-3).

**Rows** (:meth:`MachineCache.rows`): one per (worker, card kind) pair, as::

    {"worker", "name", "hostname", "online", "card_kind", "card_name", "card_total_mb", "state",
     "peak_mb", "lower_bound_mb", "driver_version", "reason", "covered", "stale_reason", "reference_name",
     "with_streaming", "streaming_reserve_mb", "waiting_for", "ram"}

for every current record of the key (whatever its worker's state), plus a
``not_tried`` row for every eligible pair without one.  Eligible pairs are
those of an active worker that serves the key's build (reports it, and the
manager's share as reachable) with a ticked ``ok`` card of the kind and a
live card reading, all read from its stored heartbeat.  A worker seen
within ``WORKER_STALENESS_SECONDS`` is online; an active worker seen
earlier is offline and its untried pairs are listed with ``online``
false, judged on the last heartbeat it sent.  Inactive (disabled) workers
give no untried rows; their records are listed with ``online`` false.
``state`` is a pair state (``unreal_machine.PAIR_STATES``); ``peak_mb`` is
the result peak once measured; ``reason`` is the failure reason of a
``failed`` pair only; ``covered`` marks a derived record; ``ram`` is
the record's RAM figures (the ``UnrealRam`` object) once measured,
else null (also for ``not_tried``).  ``reference_name`` is the name of the
worker whose test a reference-derived record (UP-6) comes from (its stored
hostname once removed), else null; ``waiting_for`` is the name of the lead
worker whose test a not-tried online pair waits for (UP-5 step 4), else null.
``with_streaming`` marks a second test with texture streaming on (#732) while it runs, and
its result when it really streamed; ``streaming_reserve_mb`` is above 0 only when nothing
but that reserve made the result not fit.  The card
name and size come from the record once measured, else from the worker's
stored card of that kind.

**Memory note** (:meth:`MachineCache.memory_note`, over the eligible
online pairs): null when one fits; ``WAITING_NOTE`` while any is testing,
not tried or ``retest_due`` (``<n>`` = distinct machines); the failed note
when the rest include a failed pair; ``TOO_BIG_NOTE`` when every pair does
not fit (the fits-nowhere stop then ends the jobs once nothing of the key
renders); ``REFUSED_PROJECT_NOTE`` when only workers that refuse the project
until their restart are left; ``NO_MACHINE_NOTE`` when no online worker is
eligible.

**Cost (NF-3):** one cache per response (:func:`machine_cache`): the share
(one query) and the active workers (one query) on first use, and the
current records of every expected key in one query (:meth:`expect` names
the response's keys before the first row is built; a key not expected
costs one more query).
"""

from datetime import timedelta
from functools import cached_property

from django.db.models import F
from django.utils import timezone

from shared.unreal.card_kind import card_kind

from ..constants import WORKER_STALENESS_SECONDS, Renderer, UnrealKind
from ..models import JobStatus, UnrealMeasurement, Worker
from ..models.workers import reported_unreal_builds, reports_share_reachable
from ..renderers.unreal_machine import (
    FAILED, FITS, NOT_TRIED, PIECE_TARGET, RETEST_DUE, TESTING, pair_card_total, pair_state_case,
    refuses_asset, serves_build,
)
from ..renderers.unreal_measured import TOO_BIG_NOTE, failed_note, record_reason
from ..worker_states import eligible_q
from ..models.unreal_measurement import SOURCE_REFERENCE as REFERENCE
from .machine_plan import leads, references, waiting_lead
from .machine_tests import pairs_of
from .sethlans_share import configured_share
from .streaming_retry import decisive_reserve_mb, ran_with_streaming

CONTEXT_KEY = '_unreal_machine_cache'
WAITING_NOTE = "Waiting for memory tests on {n} machine(s)."
NO_MACHINE_NOTE = ("No online worker with Unreal Engine build {build} has a ticked graphics card "
                   "with a live memory reading.")
NO_OTHER_MACHINE_NOTE = "No other computer that can do it is online."
REFUSED_PROJECT_NOTE = "Every online machine that could take it refuses this project until its worker is restarted."
_KEYED = (UnrealKind.RENDER, UnrealKind.AUDIO)
_WAITING = (TESTING, NOT_TRIED, RETEST_DUE)
_WORKER_FIELDS = ('pk', 'name', 'hostname', 'last_seen', 'unreal_capabilities', 'gpu_memory', 'card_status')
_RECORD_FIELDS = (
    'pk', 'asset_id', 'target_sha256', 'worker_id', 'worker_hostname', 'card_kind', 'engine_build', 'map',
    'sequence', 'preset', 'gpu_name', 'gpu_total_mb', 'peak_mb', 'job_peak_max_mb', 'lower_bound_mb',
    'driver_version', 'verdict_source', 'ram', 'verdict', 'stale_reason', 'shared_peak_mb',
    'reference__worker_id', 'reference__worker_hostname', 'streaming_forced', 'streaming_reserve_mb',
    'texture_streaming', 'worker__unreal_capabilities',
)


def machine_cache(context):
    """The response's :class:`MachineCache`, kept in the serializer ``context``."""
    cache = context.get(CONTEXT_KEY)
    if cache is None:
        cache = context[CONTEXT_KEY] = MachineCache()
    return cache


def page_keys(jobs):
    """The keys of the QUEUED Unreal render and audio ``jobs`` (no query; audio needs the piece annotation)."""
    keys = set()
    for job in jobs:
        if job.renderer != Renderer.UNREAL or job.unreal_kind not in _KEYED or job.status != JobStatus.QUEUED:
            continue
        if job.unreal_kind == UnrealKind.AUDIO:
            if hasattr(job, PIECE_TARGET):
                keys.add((job.asset_id, getattr(job, PIECE_TARGET) or ''))
        else:
            keys.add((job.asset_id, job.unreal_target_sha256))
    return keys


def _stored_card(worker, kind):
    """``(name, total MB)`` of the worker's first stored card of ``kind``, else ``(None, None)``.

    The name is the first card's of that kind whatever its tick; the size is the pair's (UP-2).
    """
    status = worker.card_status if worker is not None else None
    cards = status.get('cards') if isinstance(status, dict) else None
    for card in cards if isinstance(cards, list) else ():
        if isinstance(card, dict) and card_kind(card.get('vendor_id'), card.get('device_id'),
                                                card.get('revision_id')) == kind:
            return card.get('name') or None, pair_card_total(worker, kind)
    return None, None


class MachineCache:
    """One response's workers and current records (see the module docstring)."""

    def __init__(self):
        self.cutoff = timezone.now() - timedelta(seconds=WORKER_STALENESS_SECONDS)
        self._records, self._loaded, self._expected, self._pairs = {}, set(), set(), {}

    @cached_property
    def share(self):
        return configured_share()

    @cached_property
    def workers(self):
        """``{pk: worker}`` of every eligible worker (one query)."""
        rows = Worker.objects.filter(eligible_q()).only(*_WORKER_FIELDS).order_by('pk')
        return {worker.pk: worker for worker in rows}

    def is_online(self, worker):
        return worker is not None and worker.last_seen is not None and worker.last_seen >= self.cutoff

    def routing_builds(self):
        """``(online builds, builds of online workers that report the share reachable)`` (FR-RT-9)."""
        online, reachable = set(), set()
        for worker in self.workers.values():
            if not self.is_online(worker):
                continue
            builds = reported_unreal_builds(worker.unreal_capabilities)
            online |= builds
            if builds and reports_share_reachable(worker.unreal_capabilities, self.share):
                reachable |= builds
        return online, reachable

    def pairs(self, build, asset_id, online=True):
        """The eligible pairs of online (or offline) active workers for ``build`` and the asset, by worker pk then kind."""
        if not self.share:
            return []
        wanted = build, asset_id, online
        if wanted not in self._pairs:
            workers = [worker for worker in self.workers.values() if self.is_online(worker) == online]
            self._pairs[wanted] = pairs_of(workers, build, self.share, asset_id)
        return self._pairs[wanted]

    def expect(self, keys):
        """Name keys the response will read, so the first read loads them all in one query."""
        self._expected |= {key for key in keys if key[1]} - self._loaded

    def records(self, key):
        """The key's current records (as values rows, by pk), loading the expected keys with it."""
        if key not in self._loaded:
            self._load(self._expected | {key})
        return self._records.get(key, [])

    def _load(self, keys):
        wanted = {key for key in keys if key[1]} - self._loaded
        self._loaded |= keys
        self._expected -= keys
        if not wanted:
            return
        rows = UnrealMeasurement.objects.filter(
            current=True, asset_id__in=sorted({asset for asset, _target in wanted}),
            target_sha256__in=sorted({target for _asset, target in wanted}),
            overrides_sha256=F('project__unreal_overrides_sha256'),
        ).annotate(_pair_state=pair_state_case(), _pair_reason=record_reason()).order_by('pk').values(
            *_RECORD_FIELDS, '_pair_state', '_pair_reason')
        for row in rows:
            key = (row['asset_id'], row['target_sha256'])
            if key in wanted:
                self._records.setdefault(key, []).append(row)

    def _record_row(self, record):
        worker = self.workers.get(record['worker_id'])
        name, total = _stored_card(worker, record['card_kind'])
        state, peak = record['_pair_state'], record['peak_mb']
        return {
            'worker': record['worker_id'],
            'name': worker.name if worker is not None else record['worker_hostname'],
            'hostname': worker.hostname if worker is not None else record['worker_hostname'],
            'online': self.is_online(worker), 'card_kind': record['card_kind'],
            'card_name': record['gpu_name'] or name,
            'card_total_mb': record['gpu_total_mb'] if record['gpu_total_mb'] is not None else total,
            'state': state,
            'peak_mb': None if peak is None else max(peak, record['job_peak_max_mb'] or 0),
            'lower_bound_mb': record['lower_bound_mb'], 'driver_version': record['driver_version'] or None,
            'reason': (record['_pair_reason'] or '')[:200] if state == FAILED else None,
            'covered': record['verdict_source'] == 'covered', 'stale_reason': record['stale_reason'],
            'with_streaming': record['streaming_forced'] if state == TESTING else ran_with_streaming(record),
            'streaming_reserve_mb': decisive_reserve_mb(record),
            'reference_name': self._reference_name(record),
            'waiting_for': None, 'ram': None if peak is None else record['ram'],
        }

    def _reference_name(self, record):
        """UP-11: the reference worker's ``name`` (its stored hostname once removed) of a reference-derived record."""
        if record['verdict_source'] != REFERENCE or record['reference__worker_hostname'] is None:
            return None
        worker = self.workers.get(record['reference__worker_id'])
        return worker.name if worker is not None else record['reference__worker_hostname']

    @staticmethod
    def _untried_row(worker, kind, online, waiting=None):
        name, total = _stored_card(worker, kind)
        return {
            'worker': worker.pk, 'name': worker.name, 'hostname': worker.hostname, 'online': online, 'card_kind': kind,
            'card_name': name, 'card_total_mb': total, 'state': NOT_TRIED, 'peak_mb': None,
            'lower_bound_mb': None, 'driver_version': None, 'reason': None, 'covered': False,
            'stale_reason': '', 'with_streaming': False, 'streaming_reserve_mb': 0,
            'reference_name': None, 'waiting_for': waiting, 'ram': None,
        }

    def _waits(self, key, build, records):
        """``{(worker pk, kind): lead worker name}`` of the online pairs held by the plan's wait (UP-11).

        The wait's time cap is not read here: the sweep ends it on the next heartbeat.
        """
        pairs = self.pairs(build, key[0])
        by_pair = {(record['worker_id'], record['card_kind']): record for record in records}
        refs, lead_of = references(records), leads(pairs)
        found = {}
        for worker, kind in pairs:
            lead = None if (worker.pk, kind) in by_pair else waiting_lead((worker, kind), refs, lead_of, by_pair)
            if lead is not None:
                found[worker.pk, kind] = lead.name
        return found

    def rows(self, key, build):
        """FR-MT-U-1: the machine rows of ``key`` (``(asset id, target hash)``) for ``build``."""
        records = self.records(key)
        rows = [self._record_row(record) for record in records]
        seen = {(record['worker_id'], record['card_kind']) for record in records}
        waits = self._waits(key, build, records)
        for online in (True, False):
            rows += [self._untried_row(worker, kind, online, waits.get((worker.pk, kind)) if online else None)
                     for worker, kind in self.pairs(build, key[0], online) if (worker.pk, kind) not in seen]
        return sorted(rows, key=lambda row: (row['name'].lower(), row['card_kind'], row['worker'] or 0))

    def _online_servers(self, build):
        return [worker for worker in self.workers.values()
                if self.is_online(worker) and serves_build(worker, build, self.share)]

    def ungated_note(self, build, asset_id, without=frozenset()):
        """What a ``shots`` job waits for, or ``None`` when an online worker outside ``without`` (pks) may take it."""
        servers = [worker for worker in self._online_servers(build) if worker.pk not in without]
        if any(not refuses_asset(worker, asset_id) for worker in servers):
            return None
        return REFUSED_PROJECT_NOTE if servers else NO_OTHER_MACHINE_NOTE

    def memory_note(self, key, build, project_id, without=frozenset()):
        """FR-MT-U-2: the routing note's memory part for ``key``, or ``None`` when an online pair fits.

        ``without``: the pks of workers the job never goes to again.
        """
        pairs = [pair for pair in self.pairs(build, key[0]) if pair[0].pk not in without]
        if not pairs:
            if any(refuses_asset(worker, key[0]) for worker in self._online_servers(build)):
                return REFUSED_PROJECT_NOTE
            return NO_MACHINE_NOTE.format(build=build)
        by_pair = {(record['worker_id'], record['card_kind']): record for record in self.records(key)}
        found = [(worker, by_pair.get((worker.pk, kind))) for worker, kind in pairs]
        states = [(worker, NOT_TRIED if record is None else record['_pair_state'], record)
                  for worker, record in found]
        if any(state == FITS for _worker, state, _record in states):
            return None
        waiting = {worker.pk for worker, state, _record in states if state in _WAITING}
        if waiting:
            return WAITING_NOTE.format(n=len(waiting))
        failed = [record for _worker, state, record in states if state == FAILED]
        if failed:
            return failed_note(failed[0]['_pair_reason'], project_id)
        return TOO_BIG_NOTE
