# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: results with texture streaming on serve nobody else, and
a second test always gets a pilot of its own (#732).

Covers: a pair due its second test pilots although another machine's result
could be its reference, although a result of its own machine covers the
key, and although its vendor's lead tests; nobody waits for a lead whose
test streams (planned in the same call, or running), in the plan and on the
project page; a result measured with streaming is never a reference and
never covers.
"""

import pytest

from workers.models import UnrealMeasurement
from workers.services.machine_coverage import covering_records, needed_ranges
from workers.services.unreal_target import Target

from .machine_rows_helpers import PROJECTS
from .machine_test_helpers import current_of, heartbeat, locked_create, locked_ensure, pair_record, render_job
from .smart_pilot_helpers import LEAD_MB, SMALL_MB, derived_of, lead_fits, machine, pilot_workers
from .streaming_helpers import FORCE_KEY, forced
from .test_machine_coverage_integration import SUBSET, covering
from .unreal_helpers import unreal_asset
from .unreal_pilot_helpers import KIND, measure, pilots, ready_worker, record_of

pytestmark = pytest.mark.django_db


@pytest.fixture
def job(db):
    return render_job(unreal_asset())


@pytest.fixture
def pair(make_worker_client):
    """A 32 GB lead and a 16 GB machine of one vendor, both reporting shared memory."""
    lead, lead_client = machine(make_worker_client, 'st-lead', LEAD_MB)
    small, small_client = machine(make_worker_client, 'st-small', SMALL_MB)
    return lead, lead_client, small, small_client


def _due(job, worker, total):
    return pair_record(job.asset, job.unreal_target_sha256, worker, verdict='does_not_fit', stale='try_streaming',
                       gpu_total_mb=total, lower_bound_mb=total - 900)


def _streams(pilot):
    return record_of(pilot).streaming_forced and pilot.render_settings.get(FORCE_KEY) is True


def test_a_due_pair_is_never_derived_from_a_reference(job, pair, django_capture_on_commit_callbacks):
    lead, _lead_client, small, small_client = pair
    lead_fits(job.asset, job.unreal_target_sha256, lead, peak=5000)
    _due(job, small, SMALL_MB)
    heartbeat(small_client, small, django_capture_on_commit_callbacks)
    [pilot] = pilots(job.asset)
    assert pilot.target_worker_id == small.pk and _streams(pilot)


def test_a_due_pair_is_never_covered(worker_with_token):
    asset, worker = unreal_asset(), ready_worker(worker_with_token[0])
    covering(asset, worker)
    due = locked_create(asset, SUBSET, worker)
    measure(due, verdict='does_not_fit')
    UnrealMeasurement.objects.filter(pk=due.pk).update(stale_reason='try_streaming')
    [pilot] = locked_ensure(asset, SUBSET)
    assert _streams(pilot)
    assert current_of(asset, SUBSET.sha256(), worker) == [record_of(pilot).pk]


def test_a_due_pair_does_not_wait_for_a_testing_lead(job, pair, django_capture_on_commit_callbacks):
    lead, _lead_client, small, small_client = pair
    pair_record(job.asset, job.unreal_target_sha256, lead, pilot='QUEUED')
    _due(job, small, SMALL_MB)
    heartbeat(small_client, small, django_capture_on_commit_callbacks)
    assert _streams(derived_of(job.asset, job.unreal_target_sha256, small).pilot_job)


def test_nobody_waits_for_a_lead_planned_with_streaming(job, pair):
    """One call plans both: the lead's second test and the untried machine's own pilot."""
    lead, _lead_client, small, _small_client = pair
    _due(job, lead, LEAD_MB)
    made = locked_ensure(job.asset, Target.of(job))
    assert {pilot.target_worker_id: _streams(pilot) for pilot in made} == {lead.pk: True, small.pk: False}


@pytest.mark.parametrize('streams', [False, True], ids=['plain-lead-waits', 'streaming-lead-does-not'])
def test_nobody_waits_for_a_lead_that_tests_with_streaming(job, pair, streams, admin_client,
                                                           django_capture_on_commit_callbacks):
    lead, _lead_client, small, small_client = pair
    record = pair_record(job.asset, job.unreal_target_sha256, lead, pilot='QUEUED')
    if streams:
        forced(record)
    [key] = admin_client.get(f'{PROJECTS}{job.asset.project_id}/').data['unreal_measurement']['keys']
    waiting = {row['name']: row['waiting_for'] for row in key['machines']}
    assert waiting[small.name] == (None if streams else lead.name)
    heartbeat(small_client, small, django_capture_on_commit_callbacks)
    assert (small.pk in pilot_workers(job.asset)) is streams


def test_a_result_with_streaming_is_no_reference(job, pair, django_capture_on_commit_callbacks):
    lead, _lead_client, small, small_client = pair
    forced(lead_fits(job.asset, job.unreal_target_sha256, lead, peak=5000))
    heartbeat(small_client, small, django_capture_on_commit_callbacks)
    record = derived_of(job.asset, job.unreal_target_sha256, small)
    assert (record.verdict_source, record.pilot_job.target_worker_id, record.streaming_forced) == ('', small.pk, False)


def test_a_result_with_streaming_covers_nothing(worker_with_token):
    asset, worker = unreal_asset(), ready_worker(worker_with_token[0])
    record = covering(asset, worker)
    key = (asset, record.overrides_sha256, SUBSET, needed_ranges(SUBSET), [(worker, KIND)])
    assert covering_records(*key) == {(worker.pk, KIND): record}
    forced(record)
    assert covering_records(*key) == {}
