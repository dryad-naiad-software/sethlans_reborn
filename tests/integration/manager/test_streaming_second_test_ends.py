# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: a second memory test that ends without a verdict leaves
its pair at ``does_not_fit``, the first result (#732).

Nothing is stored when a pilot ends, so every path that ends one is run
through its own endpoint and the derived state is read by each reader: the
pair state, the farm-wide key state, the machine row, the retry, the poll,
and the stop on the next sweep with the first test's figures.  The ends
that take the test away instead (a card un-ticked, a worker disabled or
removed) leave the pair not tried, and it starts again without streaming.
"""

import pytest

from workers.models import Job, Worker
from workers.services.unreal_pilot import KeyState, key_state_of

from .fits_nowhere_helpers import error_of, statuses, stop_text
from .machine_rows_helpers import machines, note, row_of
from .machine_test_helpers import HB, KIND_AMD, current_of, heartbeat, kind_card, pair_record, render_job, set_cards
from .machine_verdict_helpers import TOTAL, poll_ids, state_of
from .streaming_helpers import FIRST_PEAK, FORCE_KEY, newest_pilot, second_body, second_pilot, spy_warning
from .unreal_helpers import unreal_asset
from .unreal_pilot_helpers import JOBS, KIND, claim, pilots, post_result, ready_worker, record_of

pytestmark = pytest.mark.django_db
ALREADY_MEASURED = 'This target is already measured; send "remeasure": true to measure it again.'


@pytest.fixture
def farm(worker_with_token, django_capture_on_commit_callbacks):
    """``(render job, worker, its client, the QUEUED second pilot)``."""
    asset = unreal_asset()
    job = render_job(asset)
    worker, client = ready_worker(worker_with_token[0]), worker_with_token[1]
    return job, worker, client, second_pilot(client, worker, asset, django_capture_on_commit_callbacks)


def _claimed(client, pilot, worker):
    assert claim(client, pilot, worker).status_code == 200


def _worker_error(admin, client, pilot, worker):
    _claimed(client, pilot, worker)
    return client.patch(f'{JOBS}{pilot.pk}/', {'status': 'ERROR', 'error_message': 'boom'}, format='json')


def _requeue_limit(admin, client, pilot, worker):
    _claimed(client, pilot, worker)
    Job.objects.filter(pk=pilot.pk).update(auto_requeue_count=3)
    return client.post(f'{JOBS}{pilot.pk}/release/', {'reason': 'dispatch_failed'}, format='json')


def _other_variables(admin, client, pilot, worker):
    _claimed(client, pilot, worker)
    resp = post_result(client, pilot.pk, second_body(overrides_sha256='f' * 64))
    assert resp.status_code == 409
    return None


def _cancel(admin, client, pilot, worker):
    return admin.post(f'{JOBS}{pilot.pk}/cancel/')


def _admin_change(admin, client, pilot, worker):
    return admin.patch(f'{JOBS}{pilot.pk}/', {'status': 'CANCELED'}, format='json')


def _delete(admin, client, pilot, worker):
    return admin.delete(f'{JOBS}{pilot.pk}/')


def _cancel_all(admin, client, pilot, worker):
    return admin.post(f'/api/projects/{pilot.asset.project_id}/cancel_all_jobs/')


ENDS = [_worker_error, _requeue_limit, _other_variables, _cancel, _admin_change, _delete, _cancel_all]


@pytest.mark.parametrize('end', ENDS, ids=lambda end: end.__name__.strip('_'))
def test_the_pair_does_not_fit_however_the_second_test_ends(farm, admin_client, end, mocker,
                                                            django_capture_on_commit_callbacks):
    job, worker, client, pilot = farm
    record = record_of(pilot)
    warning = spy_warning(mocker)
    resp = end(admin_client, client, pilot, worker)
    assert resp is None or resp.status_code in (200, 204), resp.data
    record.refresh_from_db()
    assert (record.verdict, record.stale_reason, record.current) == ('', '', True)  # derived, nothing stored
    assert state_of(record) == 'does_not_fit'
    key = key_state_of(job.asset.project, job.asset_id, record.overrides_sha256, record.target_sha256)
    assert (key.state, key.reason) == ('does_not_fit', None)
    assert warning.call_count == 1 and record.pk in warning.call_args.args
    if end is _cancel_all:  # it canceled the render job too: a new one waits for the same key
        job = render_job(job.asset, name='MtAfter')
    assert job.pk not in poll_ids(client)
    retry = admin_client.post(f'/api/projects/{job.asset.project_id}/unreal-measurement/retry/',
                              {'job_id': job.pk}, format='json')
    assert (retry.status_code, retry.data) == (409, {'error': ALREADY_MEASURED})
    # Today's rules on the next sweep: no pilot, and the only machine does not fit.
    made = len(pilots(job.asset))
    heartbeat(client, worker, django_capture_on_commit_callbacks)
    assert len(pilots(job.asset)) == made
    assert (statuses(job), error_of(job)) == (['ERROR'], stop_text(TOTAL, FIRST_PEAK))


def test_the_row_and_the_note_show_the_first_result(farm, admin_client):
    job, worker, client, pilot = farm
    _worker_error(admin_client, client, pilot, worker)
    row = row_of(machines(admin_client, job), worker)
    assert (row['state'], row['lower_bound_mb'], row['card_total_mb'], row['reason'], row['with_streaming'],
            row['streaming_reserve_mb']) == ('does_not_fit', FIRST_PEAK, TOTAL, None, False, 0)
    assert 'failed' not in note(admin_client, job)


def test_another_machine_that_fits_keeps_the_job(farm, make_worker_client, admin_client,
                                                 django_capture_on_commit_callbacks):
    """A failed second test on one machine never holds or stops a job another machine can take."""
    job, worker, client, pilot = farm
    other = ready_worker(make_worker_client('mt-streaming-fits')[0])
    pair_record(job.asset, job.unreal_target_sha256, other, verdict='fits')
    _worker_error(admin_client, client, pilot, worker)
    heartbeat(client, worker, django_capture_on_commit_callbacks)
    assert statuses(job) == ['QUEUED']


def test_a_failed_test_without_streaming_is_still_failed(worker_with_token, django_capture_on_commit_callbacks,
                                                         admin_client, mocker):
    """The rule is for the second test only: a failed first one waits for the admin, unlogged here."""
    asset = unreal_asset()
    render_job(asset)
    worker, client = ready_worker(worker_with_token[0]), worker_with_token[1]
    heartbeat(client, worker, django_capture_on_commit_callbacks)
    [pilot] = pilots(asset)
    warning = spy_warning(mocker)
    _worker_error(admin_client, client, pilot, worker)
    assert state_of(record_of(pilot)) == 'failed' and not warning.called


def test_an_unticked_card_starts_again_without_streaming(farm, django_capture_on_commit_callbacks, mocker):
    job, worker, client, pilot = farm
    warning = spy_warning(mocker)
    set_cards(worker, [kind_card(KIND_AMD, 0)])
    heartbeat(client, worker, django_capture_on_commit_callbacks)
    pilot.refresh_from_db()
    assert (pilot.status, current_of(job.asset, job.unreal_target_sha256, worker, KIND)) == ('CANCELED', [])
    set_cards(worker, [kind_card(KIND, 0)])
    heartbeat(client, worker, django_capture_on_commit_callbacks)
    again = newest_pilot(job.asset, worker)
    assert again.render_settings['unreal.card_kind'] == KIND and FORCE_KEY not in again.render_settings
    assert not record_of(again).streaming_forced and not warning.called


def test_a_disabled_worker_starts_again_without_streaming(farm, admin_client, django_capture_on_commit_callbacks,
                                                          mocker):
    job, worker, client, pilot = farm
    warning = spy_warning(mocker)
    assert admin_client.post(f'{HB}{worker.uuid}/disable/').status_code == 200
    pilot.refresh_from_db()
    assert (pilot.status, current_of(job.asset, job.unreal_target_sha256, worker, KIND)) == ('CANCELED', [])
    assert statuses(job) == ['QUEUED']
    assert admin_client.post(f'{HB}{worker.uuid}/enable/').status_code == 200
    heartbeat(client, worker, django_capture_on_commit_callbacks)
    again = newest_pilot(job.asset, worker)
    assert (again.status, again.pk != pilot.pk, FORCE_KEY in again.render_settings) == ('QUEUED', True, False)
    assert not record_of(again).streaming_forced and not warning.called


def test_a_deleted_pilot_means_failed_for_a_first_test_and_does_not_fit_for_a_second(worker_with_token):
    """The farm-wide key state of two records alike but for ``streaming_forced``."""
    asset, worker = unreal_asset(), ready_worker(worker_with_token[0])
    keys = {}
    for target, streaming in (('a1' * 32, False), ('b2' * 32, True)):
        record = pair_record(asset, target, worker, pilot='QUEUED', streaming_forced=streaming)
        record.pilot_job.delete()
        keys[streaming] = key_state_of(asset.project, asset.pk, record.overrides_sha256, target)
    assert keys == {False: KeyState('failed', 'Pilot job was deleted.'), True: KeyState('does_not_fit', None)}


def test_a_removed_worker_s_second_test_no_longer_counts(farm):
    job, worker, _client, pilot = farm
    record = record_of(pilot)
    Worker.objects.get(pk=worker.pk).delete()
    record.refresh_from_db()
    assert not record.current
    assert key_state_of(job.asset.project, job.asset_id, record.overrides_sha256, record.target_sha256).state == 'none'


def test_a_driver_change_after_the_end_gives_a_new_test(farm, admin_client, django_capture_on_commit_callbacks):
    """``stale_reason`` comes first: the ended pair is tested again, without streaming."""
    job, worker, client, pilot = farm
    _worker_error(admin_client, client, pilot, worker)
    record = record_of(pilot)
    type(record).objects.filter(pk=record.pk).update(stale_reason='driver_changed')
    assert state_of(record) == 'retest_due'
    heartbeat(client, worker, django_capture_on_commit_callbacks)
    again = newest_pilot(job.asset, worker)
    assert again.pk != pilot.pk and FORCE_KEY not in again.render_settings
