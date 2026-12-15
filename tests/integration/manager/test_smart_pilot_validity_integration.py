# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: a reference-derived record is read only while its
reference is valid (UP-6, UP-7).

Covers: when the reference turns ``does_not_fit``, stale, superseded or deleted, the derived
pair reads ``retest_due``, the poll stops offering the job and no row of
the derived machine was written; the claim payload leaves the derived
record out; the fits-nowhere check and the key state no longer count it
as a fit; a reference that turns ``does_not_fit`` between the plan's read
and the derivation gives a pilot instead of a record.
"""

import pytest

from workers.models import UnrealMeasurement
from workers.services import machine_plan
from workers.services.unreal_pilot import key_state_of

from .fits_nowhere_helpers import check_key, go_offline, overrides_of, statuses
from .machine_rows_helpers import machines, row_of
from .machine_test_helpers import KIND_OTHER, locked_ensure, render_job
from .machine_verdict_helpers import poll_ids, state_of
from .smart_pilot_helpers import LEAD_MB, SMALL_MB, derived_of, lead_fits, machine, pilot_workers
from .unreal_helpers import unreal_asset
from .unreal_pilot_helpers import KIND, claim

pytestmark = pytest.mark.django_db
HOWS = ('does_not_fit', 'stale', 'superseded', 'deleted')


def _invalidate(reference, how):
    """Turn the reference ``does_not_fit`` or stale, as a pilot result or a driver change would."""
    changes = {'does_not_fit': {'verdict': 'does_not_fit', 'lower_bound_mb': 9100},
               'stale': {'stale_reason': 'driver_changed'}, 'superseded': {'current': False}}
    if how == 'deleted':  # the derived record's reference becomes null (SET_NULL): never valid
        UnrealMeasurement.objects.filter(pk=reference.pk).delete()
    else:
        UnrealMeasurement.objects.filter(pk=reference.pk).update(**changes[how])


@pytest.fixture
def farm(make_worker_client):
    """A job, a lead with a ``fits`` result and a 16 GB machine holding a reference-derived record of it."""
    job = render_job(unreal_asset())
    lead, _lead_client = machine(make_worker_client, 'sp-lead', LEAD_MB)
    small, small_client = machine(make_worker_client, 'sp-small', SMALL_MB)
    reference = lead_fits(job.asset, job.unreal_target_sha256, lead)
    assert locked_ensure(job.asset) == []
    derived = derived_of(job.asset, job.unreal_target_sha256, small)
    assert (derived.verdict_source, derived.reference_id) == ('reference', reference.pk)
    return job, reference, derived, small, small_client


@pytest.mark.parametrize('how', HOWS)
def test_a_derived_pair_is_retest_due_and_not_offered(admin_client, farm, how):
    """UP-7: the pair reads ``retest_due``, the poll stops offering its pieces, nothing is written."""
    job, reference, derived, small, small_client = farm
    assert state_of(derived) == 'fits' and job.pk in poll_ids(small_client)
    before = {key: value for key, value in UnrealMeasurement.objects.filter(pk=derived.pk).values().get().items()
              if key != 'reference_id'}
    _invalidate(reference, how)
    assert state_of(derived) == 'retest_due'
    assert row_of(machines(admin_client, job), small)['state'] == 'retest_due'
    assert job.pk not in poll_ids(small_client)
    assert {key: value for key, value in UnrealMeasurement.objects.filter(pk=derived.pk).values().get().items()
            if key != 'reference_id'} == before


@pytest.mark.parametrize('how', HOWS)
def test_the_claim_payload_leaves_out_a_derived_record_of_an_invalid_reference(job_farm, how):
    """UP-7, FR-MT-T-3: the machine's other fits record stays in the payload, the derived one goes."""
    job, reference, small, small_client = job_farm
    resp = claim(small_client, job, small)
    assert resp.status_code == 200, resp.data
    assert sorted(entry['card_kind'] for entry in resp.data['unreal_machine_results']) == sorted([KIND, KIND_OTHER])
    _invalidate(reference, how)
    # A claimed job keeps its record; the payload is read again from the job detail.
    results = small_client.get(f'/api/jobs/{job.pk}/').data['unreal_machine_results']
    assert [entry['card_kind'] for entry in results] == [KIND_OTHER]


@pytest.fixture
def job_farm(make_worker_client):
    """A lead and a machine with two cards: a derived record for the first, its own ``fits`` for the second."""
    job = render_job(unreal_asset())
    lead, _lead_client = machine(make_worker_client, 'sp-lead', LEAD_MB)
    both, client = machine(make_worker_client, 'sp-both', SMALL_MB, KIND, KIND_OTHER)
    reference = lead_fits(job.asset, job.unreal_target_sha256, lead)
    lead_fits(job.asset, job.unreal_target_sha256, both, KIND_OTHER, peak=7000, total_mb=SMALL_MB)
    assert locked_ensure(job.asset) == []
    assert derived_of(job.asset, job.unreal_target_sha256, both).verdict_source == 'reference'
    return job, reference, both, client


def test_fits_nowhere_and_the_key_state_do_not_count_a_derived_fit(farm):
    """UP-7, fits-nowhere: with the reference ``does_not_fit`` and the derived machine off, the key is stopped."""
    job, reference, _derived, small, _client = farm
    go_offline(small)
    asset = job.asset
    check_key(job)
    assert statuses(job) == ['QUEUED']
    assert key_state_of(asset.project, asset.pk, overrides_of(asset), job.unreal_target_sha256).state == 'measured'
    _invalidate(reference, 'does_not_fit')
    assert key_state_of(asset.project, asset.pk, overrides_of(asset), job.unreal_target_sha256).state == 'does_not_fit'
    check_key(job)
    assert statuses(job) == ['ERROR']


def test_a_reference_lost_between_the_read_and_the_derivation_gives_a_pilot(make_worker_client):
    """UP-6: the derivation re-checks its reference under the locks; none made, the pair pilots."""
    job = render_job(unreal_asset())
    lead, _lead_client = machine(make_worker_client, 'sp-lead', LEAD_MB)
    small, _small_client = machine(make_worker_client, 'sp-small', SMALL_MB)
    reference = lead_fits(job.asset, job.unreal_target_sha256, lead)
    real = machine_plan.plan_steps

    def plan_then_lose_the_reference(*args, **kwargs):
        steps = real(*args, **kwargs)
        _invalidate(reference, 'does_not_fit')  # another transaction committed after the plan's read
        return steps

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(machine_plan, 'plan_steps', plan_then_lose_the_reference)
        [pilot] = locked_ensure(job.asset)
    assert pilot.target_worker_id == small.pk
    record = derived_of(job.asset, job.unreal_target_sha256, small)
    assert (record.verdict_source, record.pilot_job_id) == ('', pilot.pk)
    assert pilot_workers(job.asset) == [small.pk]
