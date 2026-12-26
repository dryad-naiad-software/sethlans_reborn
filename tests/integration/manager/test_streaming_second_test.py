# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: a memory test that does not fit is followed by exactly
one second test with texture streaming on (#732).

Covers: the first result leaves the pair due a re-test and nothing is
stopped; the sweep makes one pilot with the payload key and a record that
starts with the first figures; what each verdict of the second test gives
(a job offered with ``streaming_forced``, or the stop with its text) and no
third test; a result that may not start one; a driver change before and
during the second test, and a measure-again, start without streaming; a
release keeps the payload; a client cannot send the payload key.
"""

import pytest

from workers.models import Job, UnrealMeasurement

from .fits_nowhere_helpers import error_of, statuses, stop_text
from .machine_test_helpers import current_of, heartbeat, pair_record, render_job
from .machine_verdict_helpers import NEW_DRIVER, OLD_DRIVER, TOTAL, dnf_body, fresh, poll_ids, state_of
from .streaming_helpers import (
    FIRST_PEAK, FORCE_KEY, SECOND_PEAK, first_result, forced, newest_pilot, post, reserve_text, second_body,
    second_pilot, streaming_text,
)
from .unreal_helpers import RENDER_SETTINGS, unreal_asset
from .unreal_pilot_helpers import (
    JOBS, KIND, OTHER_SEQUENCE, claim, create_job, pilots, post_result, ready_worker, record_of, settings,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def farm(worker_with_token):
    """``(asset, render job, worker, its client)``: one machine and one waiting job."""
    asset = unreal_asset()
    return asset, render_job(asset), ready_worker(worker_with_token[0]), worker_with_token[1]


def test_the_first_result_asks_for_a_second_test_and_stops_nothing(farm, django_capture_on_commit_callbacks):
    asset, job, worker, client = farm
    record = first_result(client, worker, asset, django_capture_on_commit_callbacks)
    assert (record.verdict, record.stale_reason, state_of(record)) == ('does_not_fit', 'try_streaming', 'retest_due')
    assert statuses(job) == ['QUEUED']


def test_the_sweep_makes_one_pilot_that_streams(farm, django_capture_on_commit_callbacks):
    asset, job, worker, client = farm
    pilot = second_pilot(client, worker, asset, django_capture_on_commit_callbacks)
    heartbeat(client, worker, django_capture_on_commit_callbacks)
    first, second = pilots(asset)
    assert second == pilot and FORCE_KEY not in first.render_settings
    assert pilot.render_settings == {**first.render_settings, FORCE_KEY: True}
    record = record_of(pilot)
    assert (record.gpu_name, record.gpu_total_mb, record.lower_bound_mb, record.driver_version) == (
        'NVIDIA GeForce RTX 5090', TOTAL, FIRST_PEAK, NEW_DRIVER)
    assert (record.verdict, record.stale_reason, state_of(record)) == ('', '', 'testing')
    assert current_of(asset, job.unreal_target_sha256, worker) == [record.pk]
    assert statuses(job) == ['QUEUED']


def test_a_second_test_that_fits_offers_the_job_with_streaming(farm, django_capture_on_commit_callbacks):
    asset, job, worker, client = farm
    pilot = second_pilot(client, worker, asset, django_capture_on_commit_callbacks)
    record = post(client, worker, pilot, second_body(streaming_reserve_mb=512), django_capture_on_commit_callbacks)
    assert (record.lower_bound_mb, record.streaming_reserve_mb, state_of(record)) == (None, 512, 'fits')
    assert job.pk in poll_ids(client)
    [entry] = client.get(f'{JOBS}{job.pk}/').data['unreal_machine_results']
    assert (entry['measurement_id'], entry['peak_mb'], entry['streaming_forced']) == (record.pk, SECOND_PEAK, True)


@pytest.mark.parametrize('body, text', [
    ({}, streaming_text(TOTAL, SECOND_PEAK)),
    ({'streaming_reserve_mb': 512}, reserve_text(TOTAL, SECOND_PEAK)),
    ({'texture_streaming': 'off'}, stop_text(TOTAL, SECOND_PEAK)),
], ids=['streamed', 'only-the-reserve', 'did-not-stream'])
def test_a_second_test_that_does_not_fit_is_final(farm, body, text, django_capture_on_commit_callbacks):
    asset, job, worker, client = farm
    pilot = second_pilot(client, worker, asset, django_capture_on_commit_callbacks)
    # A worker that said "possible" again could not start a third test.
    result = second_body('does_not_fit', streaming_possible=True, **body)
    record = post(client, worker, pilot, result, django_capture_on_commit_callbacks)
    assert (record.stale_reason, state_of(record)) == ('', 'does_not_fit')
    assert (statuses(job), error_of(job)) == (['ERROR'], text)
    render_job(asset, name='MtAgain')
    heartbeat(client, worker, django_capture_on_commit_callbacks)
    assert len(pilots(asset)) == 2


def test_a_result_that_cannot_stream_stops_as_before(farm, django_capture_on_commit_callbacks):
    asset, job, worker, client = farm
    record = first_result(client, worker, asset, django_capture_on_commit_callbacks, streaming_possible=False)
    assert (record.stale_reason, statuses(job), error_of(job)) == ('', ['ERROR'], stop_text(TOTAL, FIRST_PEAK))


def test_a_driver_change_before_the_second_test_starts_without_streaming(farm, django_capture_on_commit_callbacks):
    """The new driver, told by another key's result, overwrites the reason."""
    asset, _job, worker, client = farm
    render_job(asset, name='MtOther', render_settings=settings(sequence=OTHER_SEQUENCE))
    heartbeat(client, worker, django_capture_on_commit_callbacks)
    first, other = sorted(pilots(asset), key=lambda p: p.render_settings['unreal.sequence'] == OTHER_SEQUENCE)
    record = post(client, worker, first, dnf_body(streaming_possible=True, driver_version=OLD_DRIVER),
                  django_capture_on_commit_callbacks)
    assert record.stale_reason == 'try_streaming'
    post(client, worker, other, second_body(texture_streaming='off', driver_version=NEW_DRIVER),
         django_capture_on_commit_callbacks)
    assert fresh(record).stale_reason == 'driver_changed'
    heartbeat(client, worker, django_capture_on_commit_callbacks)
    pilot = newest_pilot(asset, worker)
    assert pilot.render_settings == first.render_settings and pilot.pk not in (first.pk, other.pk)
    assert not record_of(pilot).streaming_forced


def test_a_driver_change_during_the_second_test_starts_again_without_streaming(
        farm, django_capture_on_commit_callbacks):
    asset, job, worker, client = farm
    pilot = second_pilot(client, worker, asset, django_capture_on_commit_callbacks)
    assert claim(client, pilot, worker).status_code == 200
    UnrealMeasurement.objects.filter(pk=record_of(pilot).pk).update(stale_reason='driver_changed')
    assert state_of(record_of(pilot)) == 'retest_due'
    # Its own late result keeps the reason, and the next sweep tests without streaming.
    with django_capture_on_commit_callbacks(execute=True):
        assert post_result(client, pilot.pk, second_body('does_not_fit', streaming_possible=True)).status_code == 200
    assert (record_of(pilot).stale_reason, statuses(job)) == ('driver_changed', ['QUEUED'])
    heartbeat(client, worker, django_capture_on_commit_callbacks)
    again = newest_pilot(asset, worker)
    assert again.pk != pilot.pk and FORCE_KEY not in again.render_settings
    assert not record_of(again).streaming_forced


def test_a_superseded_first_result_asks_for_nothing(farm, django_capture_on_commit_callbacks):
    asset, job, worker, client = farm
    heartbeat(client, worker, django_capture_on_commit_callbacks)
    [pilot] = pilots(asset)
    UnrealMeasurement.objects.filter(pilot_job=pilot).update(current=False)
    pair_record(asset, job.unreal_target_sha256, worker, pilot='QUEUED')
    Job.objects.filter(pk=pilot.pk).update(status='RENDERING', assigned_worker=worker, claim_generation=1)
    client.credentials(HTTP_X_SETHLANS_CLAIM_GENERATION='1', **client._credentials)
    resp = post_result(client, pilot.pk, second_body('does_not_fit', streaming_possible=True))
    assert resp.status_code == 200, resp.data
    assert record_of(pilot).stale_reason == ''


@pytest.mark.parametrize('remeasure', [False, True], ids=['plain', 'remeasure'])
def test_only_a_plain_retry_of_a_due_pair_streams(farm, admin_client, remeasure, django_capture_on_commit_callbacks):
    asset, job, worker, client = farm
    first_result(client, worker, asset, django_capture_on_commit_callbacks)
    resp = admin_client.post(f'/api/projects/{asset.project_id}/unreal-measurement/retry/',
                             {'job_id': job.pk, 'remeasure': remeasure}, format='json')
    assert resp.status_code == 201, resp.data
    pilot = Job.objects.get(pk=resp.data['pilot_job_id'])
    assert (record_of(pilot).streaming_forced, FORCE_KEY in pilot.render_settings) == (not remeasure, not remeasure)


def test_a_released_second_test_is_still_the_same_job(farm, django_capture_on_commit_callbacks):
    asset, _job, worker, client = farm
    pilot = second_pilot(client, worker, asset, django_capture_on_commit_callbacks)
    assert claim(client, pilot, worker).status_code == 200
    resp = client.post(f'{JOBS}{pilot.pk}/release/', {'reason': 'shutdown'}, format='json')
    assert resp.status_code == 200, resp.data
    heartbeat(client, worker, django_capture_on_commit_callbacks)
    pilot.refresh_from_db()
    assert (pilot.status, pilot.render_settings[FORCE_KEY], newest_pilot(asset, worker).pk) == (
        'QUEUED', True, pilot.pk)


def test_a_later_spill_of_a_fitting_second_test_starts_no_other(farm, django_capture_on_commit_callbacks):
    """A spill is a shortage the reserve did not cover: final, and not blamed on the reserve."""
    asset, job, worker, client = farm
    record = pair_record(asset, job.unreal_target_sha256, worker, verdict='does_not_fit', gpu_total_mb=TOTAL,
                         lower_bound_mb=9000, texture_streaming='fully_load', streaming_reserve_mb=512)
    forced(record, verdict_source='spill')
    heartbeat(client, worker, django_capture_on_commit_callbacks)
    assert (pilots(asset), statuses(job), error_of(job)) == ([], ['ERROR'], streaming_text(TOTAL, 9000))


def test_a_client_cannot_send_the_payload_key(farm, admin_client):
    asset, _job, _worker, _client = farm
    resp = create_job(admin_client, asset, name='Sneaky', render_settings={**RENDER_SETTINGS, FORCE_KEY: True})
    assert resp.status_code == 400
    assert f"'{FORCE_KEY}' is set by sequence renders only." in resp.data['render_settings']


def test_a_result_without_streaming_says_so_to_the_worker(farm, django_capture_on_commit_callbacks):
    asset, job, worker, client = farm
    pair_record(asset, job.unreal_target_sha256, worker, KIND, verdict='fits', texture_streaming='fully_load')
    [entry] = client.get(f'{JOBS}{job.pk}/').data['unreal_machine_results']
    assert entry['streaming_forced'] is False  # the flag, never the reported word
