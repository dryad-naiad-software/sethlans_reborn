# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: the smart pilot plan through the heartbeat sweep
(UP-2 to UP-6, UP-10).

Covers: the lead of each vendor is the same whichever machine's heartbeat
runs first, a machine whose reader does not measure shared memory pilots
at once; a lead's ``fits`` result gives a smaller pair a reference-derived
record with the copied figures only under 60% of its card (the boundary
included), also when the lead's result came through ``pilot-result/``; a
lead that does not fit or failed gives the waiting pair a pilot; a pair
that cannot be derived (no ``shared``, unknown size, a reference without
a shared peak) pilots.  Nothing here repeats the unit cases of the plan.
"""

import pytest

from workers.models import UnrealMeasurement

from .machine_test_helpers import KIND_AMD, heartbeat, pair_record, render_job
from .machine_verdict_helpers import peak_body
from .smart_pilot_helpers import (
    AMD_MB, BIG_MB, LEAD_MB, SHARED_PEAK, SMALL_MB, derived_of, lead_fits, machine, pilot_workers,
)
from .unreal_helpers import unreal_asset
from .unreal_pilot_helpers import claim, pilots, post_result

pytestmark = pytest.mark.django_db
ORDER = ('small', 'lead', 'amd', 'big')


@pytest.fixture
def job(db):
    return render_job(unreal_asset())


@pytest.fixture
def pair(make_worker_client):
    """A 32 GB lead and a 16 GB machine of one vendor, both reporting shared memory."""
    lead, lead_client = machine(make_worker_client, 'sp-lead', LEAD_MB)
    small, small_client = machine(make_worker_client, 'sp-small', SMALL_MB)
    return lead, lead_client, small, small_client


@pytest.mark.parametrize('first', ORDER)
def test_the_leads_are_the_same_whichever_heartbeat_runs_first(job, make_worker_client, first,
                                                               django_capture_on_commit_callbacks):
    """UP-4, UP-5: the 32 GB and 20 GB leads and the 48 GB pair without ``shared`` pilot; the 16 GB waits."""
    farm = {
        'lead': machine(make_worker_client, 'sp-lead', LEAD_MB), 'small': machine(make_worker_client, 'sp-small', SMALL_MB),
        'amd': machine(make_worker_client, 'sp-amd', AMD_MB, KIND_AMD),
        'big': machine(make_worker_client, 'sp-big', BIG_MB, shared=False),
    }
    alone = {'small': 'lead', 'lead': 'lead', 'amd': 'amd', 'big': 'big'}
    names = (first,) + tuple(name for name in ORDER if name != first)
    for position, name in enumerate(names):
        worker, client = farm[name]
        heartbeat(client, worker, django_capture_on_commit_callbacks)
        if position == 0:
            assert pilot_workers(job.asset) == [farm[alone[name]][0].pk], name
    assert pilot_workers(job.asset) == sorted(farm[name][0].pk for name in ('lead', 'amd', 'big'))
    assert not UnrealMeasurement.objects.filter(worker=farm['small'][0]).exists()


@pytest.mark.parametrize('peak, derived', [(9000, True), (9830, True), (9831, False)],
                         ids=['9000-derived', '9830-just-under-60%', '9831-just-over-60%'])
def test_a_reference_gives_a_derived_record_only_under_60_percent(job, pair, peak, derived,
                                                                  django_capture_on_commit_callbacks):
    """UP-5 step 2, UP-6: 60% of 16,384 MB is 9,830.4 MB; a derived record copies the lead's figures."""
    lead, _lead_client, small, small_client = pair
    reference = lead_fits(job.asset, job.unreal_target_sha256, lead, peak=peak, job_peak_max_mb=peak)
    heartbeat(small_client, small, django_capture_on_commit_callbacks)
    record = derived_of(job.asset, job.unreal_target_sha256, small)
    if not derived:
        assert (record.verdict_source, record.verdict, record.reference_id) == ('', '', None)
        assert pilot_workers(job.asset) == [small.pk]
        return
    assert (record.verdict, record.verdict_source, record.reference_id) == ('fits', 'reference', reference.pk)
    assert (record.peak_mb, record.shared_peak_mb, record.driver_version, record.baseline_used_mb) == (
        peak, SHARED_PEAK, '', 0)
    assert (record.gpu_total_mb, record.lower_bound_mb, record.pilot_job_id) == (SMALL_MB, None, None)
    assert pilots(job.asset) == []


def test_a_lead_pilot_that_fits_through_the_endpoint_gives_the_waiting_pair_a_derived_record(
        job, pair, django_capture_on_commit_callbacks):
    """UP-5 steps 3 and 4, UP-6: the lead's real ``pilot-result/`` at 9,000 MB ends the wait."""
    lead, lead_client, small, small_client = pair
    heartbeat(small_client, small, django_capture_on_commit_callbacks)
    [pilot] = pilots(job.asset)
    assert pilot.target_worker_id == lead.pk and not UnrealMeasurement.objects.filter(worker=small).exists()
    assert claim(lead_client, pilot, lead).status_code == 200
    resp = post_result(lead_client, pilot.pk, peak_body(9000, shared_peak_mb=SHARED_PEAK))
    assert resp.status_code == 200, resp.data
    heartbeat(small_client, small, django_capture_on_commit_callbacks)
    record = derived_of(job.asset, job.unreal_target_sha256, small)
    assert (record.verdict_source, record.reference.worker_id, record.peak_mb) == ('reference', lead.pk, 9000)
    assert pilot_workers(job.asset) == [lead.pk]


@pytest.mark.parametrize('lead_state', [{'verdict': 'does_not_fit'}, {'pilot': 'ERROR', 'error': 'boom'}],
                         ids=['does_not_fit', 'failed'])
def test_a_lead_without_a_fits_result_gives_the_waiting_pair_a_pilot(job, pair, lead_state,
                                                                     django_capture_on_commit_callbacks):
    """UP-5 steps 4 and 5: no reference and a lead that is not testing: the pair pilots itself."""
    lead, _lead_client, small, small_client = pair
    pair_record(job.asset, job.unreal_target_sha256, lead, gpu_total_mb=LEAD_MB, **lead_state)
    heartbeat(small_client, small, django_capture_on_commit_callbacks)
    assert small.pk in pilot_workers(job.asset)
    assert derived_of(job.asset, job.unreal_target_sha256, small).pilot_job_id is not None


@pytest.mark.parametrize('case', ['no_shared', 'unknown_size', 'no_shared_peak'])
def test_a_pair_that_cannot_be_derived_pilots(job, make_worker_client, case, django_capture_on_commit_callbacks):
    """UP-2, UP-3, UP-10: no ``shared``, an unknown size or a reference without a shared peak pilot."""
    lead, _lead_client = machine(make_worker_client, 'sp-lead', LEAD_MB)
    small, small_client = machine(make_worker_client, 'sp-small', None if case == 'unknown_size' else SMALL_MB,
                                  shared=case != 'no_shared')
    lead_fits(job.asset, job.unreal_target_sha256, lead, shared_peak_mb=None if case == 'no_shared_peak' else SHARED_PEAK)
    heartbeat(small_client, small, django_capture_on_commit_callbacks)
    record = derived_of(job.asset, job.unreal_target_sha256, small)
    assert (record.verdict_source, record.reference_id) == ('', None)
    assert [p.target_worker_id for p in pilots(job.asset)] == [small.pk]
