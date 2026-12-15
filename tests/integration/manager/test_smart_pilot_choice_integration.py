# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: which result is the reference and which pair is the
lead, and when a pair pilots instead of deriving (UP-3,
UP-4, UP-5 steps 2 to 5), through the heartbeat sweep and the retry.

Covers: the reference is the largest card, then the largest result peak,
then the lowest pk, and never a ``reference``, ``spill`` or ``job_peak``
record; a reference on a smaller card or on the pair's own worker is never
used; the result peak is ``max(peak_mb, job_peak_max_mb)``; the lead is the
largest card, then the lowest worker pk, then the lowest kind; a lead at
the open-pilot cap gives the waiting pair its own pilot (the lock-free
read agrees, and the admin retry does not answer "already queued"); a
heartbeat reads past more than ``SWEEP_MAX_KEYS`` waiting keys to a key it
can serve.
"""

import pytest

from workers.models import Job, UnrealMeasurement
from workers.services import machine_sweep
from workers.services.machine_sweep import SWEEP_MAX_KEYS, SWEEP_READ_FACTOR
from workers.services.machine_tests import MAX_OPEN_PILOTS, would_write
from workers.services.unreal_target import Target

from .machine_test_helpers import KIND_OTHER, heartbeat, pair_record, render_job
from .smart_pilot_helpers import LEAD_MB, SMALL_MB, derived_of, lead_fits, machine, pilot_workers
from .unreal_helpers import unreal_asset
from .unreal_pilot_helpers import pilots

pytestmark = pytest.mark.django_db


@pytest.fixture
def job(db):
    return render_job(unreal_asset())


def _pilot_targets(asset):
    return sorted((p.target_worker_id, p.render_settings['unreal.card_kind']) for p in pilots(asset))


@pytest.mark.parametrize('candidates, chosen', [
    ([(LEAD_MB, 5000), (20480, 6000)], 0), ([(20480, 5000), (20480, 6000)], 1), ([(20480, 5000), (20480, 5000)], 0),
], ids=['largest-card', 'largest-peak', 'lowest-pk'])
def test_the_reference_is_the_largest_card_then_peak_then_pk(job, make_worker_client, candidates, chosen,
                                                             django_capture_on_commit_callbacks):
    """UP-3: among the vendor's measured results the order is card size, result peak, then pk."""
    records = [lead_fits(job.asset, job.unreal_target_sha256, machine(make_worker_client, f'sp-c{n}', total)[0],
                         peak=peak, total_mb=total) for n, (total, peak) in enumerate(candidates)]
    small, client = machine(make_worker_client, 'sp-small', SMALL_MB)
    heartbeat(client, small, django_capture_on_commit_callbacks)
    assert derived_of(job.asset, job.unreal_target_sha256, small).reference_id == records[chosen].pk


@pytest.mark.parametrize('source', ['reference', 'spill', 'job_peak'])
def test_only_a_result_measured_on_its_own_machine_is_a_reference(job, make_worker_client, source,
                                                                  django_capture_on_commit_callbacks):
    """UP-3: a record whose ``verdict_source`` is not ``pilot`` or ``covered`` is never a reference; the pair pilots."""
    lead, _client = machine(make_worker_client, 'sp-lead', LEAD_MB)
    small, client = machine(make_worker_client, 'sp-small', SMALL_MB)
    record = lead_fits(job.asset, job.unreal_target_sha256, lead)
    UnrealMeasurement.objects.filter(pk=record.pk).update(verdict_source=source)
    heartbeat(client, small, django_capture_on_commit_callbacks)
    assert derived_of(job.asset, job.unreal_target_sha256, small).pilot_job.target_worker_id == small.pk


def test_the_result_peak_is_the_larger_of_the_two_peaks(job, make_worker_client, django_capture_on_commit_callbacks):
    """UP-5 step 2, result peak: ``peak_mb`` 9,000 with ``job_peak_max_mb`` 9,831 is over 60% of 16,384 MB: a pilot."""
    lead, _client = machine(make_worker_client, 'sp-lead', LEAD_MB)
    small, client = machine(make_worker_client, 'sp-small', SMALL_MB)
    lead_fits(job.asset, job.unreal_target_sha256, lead, peak=9000, job_peak_max_mb=9831)
    heartbeat(client, small, django_capture_on_commit_callbacks)
    assert derived_of(job.asset, job.unreal_target_sha256, small).pilot_job_id is not None


def test_a_reference_on_a_smaller_card_is_not_used(job, make_worker_client, django_capture_on_commit_callbacks):
    """UP-5 step 2: a 32 GB pair never derives from a 16 GB result (a stale 32 GB lead, a fitting 16 GB own pilot)."""
    big, big_client = machine(make_worker_client, 'sp-big', LEAD_MB)
    mid, _mid_client = machine(make_worker_client, 'sp-mid', SMALL_MB)
    pair_record(job.asset, job.unreal_target_sha256, big, verdict='fits', stale='driver_changed', gpu_total_mb=LEAD_MB)
    lead_fits(job.asset, job.unreal_target_sha256, mid, peak=5000, total_mb=SMALL_MB)
    heartbeat(big_client, big, django_capture_on_commit_callbacks)
    assert derived_of(job.asset, job.unreal_target_sha256, big).pilot_job.target_worker_id == big.pk


def test_a_reference_on_the_pairs_own_worker_is_never_used(job, make_worker_client, django_capture_on_commit_callbacks):
    """UP-5 step 2: another kind of the same vendor and worker is not "another machine": no derived record, the pair pilots."""
    lead, _lead_client = machine(make_worker_client, 'sp-lead', LEAD_MB)
    both, client = machine(make_worker_client, 'sp-both', SMALL_MB, '10de:2b85:00a1', KIND_OTHER)
    pair_record(job.asset, job.unreal_target_sha256, lead, pilot='QUEUED', gpu_total_mb=LEAD_MB)
    lead_fits(job.asset, job.unreal_target_sha256, both, KIND_OTHER, peak=5000, total_mb=SMALL_MB)
    heartbeat(client, both, django_capture_on_commit_callbacks)
    record = derived_of(job.asset, job.unreal_target_sha256, both, '10de:2b85:00a1')
    assert (record.verdict_source, record.reference_id) == ('', None) and record.pilot_job_id is not None


def test_the_lead_of_equal_cards_is_the_lowest_worker_pk(job, make_worker_client, django_capture_on_commit_callbacks):
    """UP-4: equal sizes: the lead is the worker with the lowest pk, whichever heartbeat runs first."""
    first, _first_client = machine(make_worker_client, 'sp-first', LEAD_MB)
    second, second_client = machine(make_worker_client, 'sp-second', LEAD_MB)
    heartbeat(second_client, second, django_capture_on_commit_callbacks)
    assert _pilot_targets(job.asset) == [(first.pk, '10de:2b85:00a1')]


def test_the_lead_of_equal_cards_on_one_worker_is_the_lowest_kind(job, make_worker_client,
                                                                  django_capture_on_commit_callbacks):
    """UP-4, UP-5 step 4: equal sizes on one worker: the lowest kind leads; the other kind never waits for its own worker."""
    both, client = machine(make_worker_client, 'sp-both', LEAD_MB, '10de:2b85:00a1', KIND_OTHER)
    heartbeat(client, both, django_capture_on_commit_callbacks)
    assert _pilot_targets(job.asset) == sorted([(both.pk, KIND_OTHER), (both.pk, '10de:2b85:00a1')])
    lead_record = derived_of(job.asset, job.unreal_target_sha256, both, KIND_OTHER)
    assert lead_record.pilot_job.render_settings['unreal.card_kind'] == KIND_OTHER


@pytest.fixture
def capped(job, make_worker_client):
    """A lead with ``MAX_OPEN_PILOTS`` QUEUED pilots of other keys and a 16 GB machine; ``(lead, small, client)``."""
    lead, _lead_client = machine(make_worker_client, 'sp-lead', LEAD_MB)
    small, client = machine(make_worker_client, 'sp-small', SMALL_MB)
    filler = unreal_asset(job.asset.project, name='MtCapFill')
    for number in range(MAX_OPEN_PILOTS):
        pair_record(filler, f'{number:064x}', lead, pilot='QUEUED')
    return lead, small, client


def test_a_lead_at_the_cap_gives_the_waiting_pair_its_own_pilot(job, capped, django_capture_on_commit_callbacks):
    """UP-5 step 4: the lead cannot get a pilot, so the pair pilots; the lock-free read says it writes."""
    _lead, small, client = capped
    assert would_write(job.asset.project, job.asset, Target.of(job), small.pk)
    heartbeat(client, small, django_capture_on_commit_callbacks)
    assert _pilot_targets(job.asset) == [(small.pk, '10de:2b85:00a1')]


def test_a_retry_with_the_lead_at_the_cap_is_not_already_pending(admin_client, job, capped):
    """FR-MT-P-4, UP-5: the plain retry makes the pilot of the pair and does not answer "already queued or running"."""
    _lead, small, _client = capped
    resp = admin_client.post(f'/api/projects/{job.asset.project_id}/unreal-measurement/retry/',
                             {'job_id': job.pk}, format='json')
    assert resp.status_code == 201, resp.data
    assert pilot_workers(job.asset) == [small.pk]


def test_a_heartbeat_reads_past_waiting_keys_to_one_it_can_serve(job, make_worker_client,
                                                                 django_capture_on_commit_callbacks):
    """UP-5: more than ``SWEEP_MAX_KEYS`` keys where the worker only waits do not hide a later derivable key."""
    assert SWEEP_MAX_KEYS + 1 <= SWEEP_READ_FACTOR * SWEEP_MAX_KEYS
    lead, _lead_client = machine(make_worker_client, 'sp-lead', LEAD_MB)
    small, client = machine(make_worker_client, 'sp-small', SMALL_MB)
    project = job.asset.project
    for number in range(SWEEP_MAX_KEYS + 1):
        waiting = render_job(unreal_asset(project, name=f'MtWait{number}'), name=f'MtWait{number}')
        pair_record(waiting.asset, waiting.unreal_target_sha256, lead, pilot='RENDERING', gpu_total_mb=LEAD_MB)
    serve = render_job(unreal_asset(project, name='MtServe'), name='MtServe')
    lead_fits(serve.asset, serve.unreal_target_sha256, lead)
    heartbeat(client, small, django_capture_on_commit_callbacks)
    assert derived_of(serve.asset, serve.unreal_target_sha256, small).verdict_source == 'reference'
    assert UnrealMeasurement.objects.filter(worker=small).count() == 1


def test_a_key_canceled_after_the_read_gets_no_pilot(job, make_worker_client, django_capture_on_commit_callbacks):
    """UP-5 (re-read under the lock): the last QUEUED job of the key canceled after the lock-free read: no pilot."""
    worker, client = machine(make_worker_client, 'sp-solo', LEAD_MB)
    real = machine_sweep.writing_rows

    def read_then_cancel(*args, **kwargs):
        rows = real(*args, **kwargs)
        assert rows, "the read found nothing to write"
        Job.objects.filter(pk=job.pk).update(status='CANCELED')
        return rows

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(machine_sweep, 'writing_rows', read_then_cancel)
        heartbeat(client, worker, django_capture_on_commit_callbacks)
    assert pilots(job.asset) == [] and not UnrealMeasurement.objects.filter(worker=worker).exists()
