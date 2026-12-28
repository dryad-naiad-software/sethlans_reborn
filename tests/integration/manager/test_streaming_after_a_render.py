# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: a render that needs more graphics memory than its memory
test found is followed by a second test with texture streaming on, as a
memory test that does not fit is (#787).

Covers: the corrected result asks for the test in the same write, so the
fits-nowhere check never sees a final "does not fit" and the waiting jobs
stay; the sweep makes one pilot and the job is then offered with streaming;
what asks for none (a worker that does not say so or says no, a result
measured with streaming); what another program did changes nothing by itself; the covering result; a second report
of the same result, also when only the second one can ask; a result that is due anyway; the body key.
"""

import pytest

from workers.models import Job, UnrealMeasurement

from .fits_nowhere_helpers import statuses
from .machine_test_helpers import heartbeat, render_job
from .machine_verdict_helpers import LARGEST_FITS_PEAK, state_of
from .memory_report_helpers import (
    accepted, contention, derive_from, keyed_record, post_report, rendering_render, report_body, self_spill, state,
)
from .streaming_helpers import FORCE_KEY, SECOND_PEAK, forced, post, second_body
from .unreal_helpers import unreal_asset
from .unreal_pilot_helpers import JOBS, claim, pilots, ready_worker, record_of

pytestmark = pytest.mark.django_db

OVER = LARGEST_FITS_PEAK + 1


@pytest.fixture
def farm(worker_with_token):
    """``(asset, rendering job, its result, waiting job of the same key, worker, client)``."""
    asset, (worker, client) = unreal_asset(), worker_with_token
    job, record = rendering_render(asset, ready_worker(worker), client)
    return asset, job, record, render_job(asset, name='MtWaiting'), worker, client


def _report(client, job, body, capture, result):
    with capture(execute=True):  # the fits-nowhere check of the changed key runs too
        accepted(client, job, body, result=result)


def _fail(client, job):
    """The render ends after its report, as the worker sends it."""
    ended = client.patch(f'{JOBS}{job.pk}/', {'status': 'ERROR', 'error_message': 'Unreal render failed.'}, format='json')
    assert ended.status_code == 200, ended.data


@pytest.mark.parametrize('make, source', [
    (lambda record: self_spill(record, streaming_possible=True), 'spill'),
    (lambda record: report_body(record, job_peak_mb=OVER, streaming_possible=True), 'job_peak'),
    (lambda record: contention(record, job_peak_mb=OVER, streaming_possible=True), 'job_peak'),
], ids=['spill', 'job-peak', 'own-peak-beside-another-program'])
def test_a_render_that_did_not_fit_gets_one_second_test(farm, django_capture_on_commit_callbacks, make, source):
    asset, job, record, waiting, worker, client = farm
    _report(client, job, make(record), django_capture_on_commit_callbacks, 'retest_due')
    assert state(record)[:3] == ('does_not_fit', source, 'try_streaming') and statuses(waiting) == ['QUEUED']
    _fail(client, job)
    for _ in range(2):
        heartbeat(client, worker, django_capture_on_commit_callbacks)
    [pilot] = pilots(asset)
    assert pilot.render_settings[FORCE_KEY] is True and record_of(pilot).streaming_forced
    assert statuses(waiting) == ['QUEUED']
    second = post(client, worker, pilot, second_body(), django_capture_on_commit_callbacks)
    [entry] = client.get(f'{JOBS}{waiting.pk}/').data['unreal_machine_results']
    assert (entry['measurement_id'], entry['peak_mb'], entry['streaming_forced']) == (second.pk, SECOND_PEAK, True)


@pytest.mark.parametrize('make', [
    lambda record: self_spill(record),
    lambda record: self_spill(record, streaming_possible=False),
    lambda record: self_spill(forced(record, texture_streaming='fully_load'), streaming_possible=True),
], ids=['older-worker', 'not-possible', 'streamed-already'])
def test_what_asks_for_no_second_test(farm, django_capture_on_commit_callbacks, make):
    """The result is corrected as before and final: the waiting job has no machine left."""
    asset, job, record, waiting, worker, client = farm
    _report(client, job, make(record), django_capture_on_commit_callbacks, 'does_not_fit')
    assert state(record)[2] == ''
    _fail(client, job)
    heartbeat(client, worker, django_capture_on_commit_callbacks)
    assert pilots(asset) == [] and statuses(waiting) == ['ERROR']


@pytest.mark.parametrize('make', [report_body, contention], ids=['no-spill', 'another-program'])
def test_what_fits_stays_as_it_is(farm, django_capture_on_commit_callbacks, make):
    _asset, job, record, waiting, _worker, client = farm
    _report(client, job, make(record, streaming_possible=True), django_capture_on_commit_callbacks, 'fits')
    assert state(record)[:3] == ('fits', 'pilot', '') and statuses(waiting) == ['QUEUED']


def test_the_covering_result_asks_too(farm, django_capture_on_commit_callbacks):
    """It is measured without streaming and stops fitting with the same write."""
    asset, job, record, _waiting, worker, client = farm
    covering = keyed_record(asset, 'c1' * 32, worker, peak=9800)
    derive_from(record, covering)
    _report(client, job, self_spill(record, streaming_possible=True), django_capture_on_commit_callbacks, 'retest_due')
    assert state(record)[:3] == state(covering)[:3] == ('does_not_fit', 'spill', 'try_streaming')


def test_a_second_report_of_the_result_changes_nothing(farm, django_capture_on_commit_callbacks):
    """Two shots of one key on the machine; the second says that streaming is not possible."""
    _asset, job, record, waiting, worker, client = farm
    assert claim(client, waiting, worker).status_code == 200
    _report(client, job, self_spill(record, streaming_possible=True), django_capture_on_commit_callbacks, 'retest_due')
    before = state(record)
    _report(client, waiting, self_spill(record, streaming_possible=False), django_capture_on_commit_callbacks,
            'retest_due')
    assert state(record) == before


@pytest.mark.parametrize('first', [
    lambda record: report_body(record, job_peak_mb=OVER, streaming_possible=False),
    lambda record: self_spill(record),
], ids=['peak-from-loading', 'spill-without-an-answer'])
def test_a_later_spill_of_the_render_still_asks(farm, django_capture_on_commit_callbacks, first):
    """Which of two reports comes first does not decide it. A job that was ended in between stays ended."""
    asset, job, record, second, worker, client = farm
    covering = keyed_record(asset, 'c1' * 32, worker, peak=9800)
    derive_from(record, covering)
    assert claim(client, second, worker).status_code == 200
    waiting = render_job(asset, name='MtEnded')
    _report(client, job, first(record), django_capture_on_commit_callbacks, 'does_not_fit')
    before = state(record)
    Job.objects.filter(pk=waiting.pk).update(status='ERROR')
    _report(client, second, self_spill(record, streaming_possible=True), django_capture_on_commit_callbacks, 'retest_due')
    assert state(record) == (*before[:2], 'try_streaming', *before[3:]) and state(covering)[2] == 'try_streaming'
    _fail(client, job)
    _fail(client, second)
    render_job(asset, name='MtNew')
    heartbeat(client, worker, django_capture_on_commit_callbacks)
    assert [pilot.render_settings.get(FORCE_KEY) for pilot in pilots(asset)] == [True] and statuses(waiting) == ['ERROR']


def test_a_covering_result_that_was_turned_before_asks_too(farm, django_capture_on_commit_callbacks):
    asset, job, record, _waiting, worker, client = farm
    covering = keyed_record(asset, 'c1' * 32, worker, verdict='does_not_fit')
    UnrealMeasurement.objects.filter(pk=covering.pk).update(verdict_source='job_peak')
    derive_from(record, covering)
    _report(client, job, self_spill(record, streaming_possible=True), django_capture_on_commit_callbacks, 'retest_due')
    assert state(record)[:3] == ('does_not_fit', 'spill', 'try_streaming')
    assert state(covering)[:3] == ('does_not_fit', 'job_peak', 'try_streaming')


@pytest.mark.parametrize('fields, make', [
    ({'streaming_forced': True}, self_spill),
    ({'verdict_source': 'pilot'}, self_spill),
    ({'current': False}, self_spill),
    ({}, lambda record, **_possible: self_spill(record, streaming_possible=False)),
    ({}, contention),
], ids=['streamed', 'its-own-test', 'superseded', 'not-possible', 'another-program'])
def test_a_later_report_that_asks_for_nothing(farm, django_capture_on_commit_callbacks, fields, make):
    _asset, job, record, _waiting, _worker, client = farm
    UnrealMeasurement.objects.filter(pk=record.pk).update(
        **{'verdict': 'does_not_fit', 'verdict_source': 'job_peak', **fields})
    before = state(record)
    with django_capture_on_commit_callbacks(execute=True):
        assert post_report(client, job, make(record, streaming_possible=True)).status_code == 200
    assert state(record) == before


def test_a_result_that_is_due_anyway_keeps_its_reason(farm, django_capture_on_commit_callbacks):
    """After a new driver the pair starts again without streaming."""
    _asset, job, record, _waiting, _worker, client = farm
    UnrealMeasurement.objects.filter(pk=record.pk).update(stale_reason='driver_changed')
    _report(client, job, self_spill(record, streaming_possible=True), django_capture_on_commit_callbacks, 'retest_due')
    record.refresh_from_db()
    assert (record.verdict, record.stale_reason, state_of(record)) == ('does_not_fit', 'driver_changed', 'retest_due')


@pytest.mark.parametrize('value', [None, 1, 0, 'true', 'false', []])
def test_the_key_is_a_real_boolean(farm, value):
    _asset, job, record, _waiting, _worker, client = farm
    response = post_report(client, job, self_spill(record, streaming_possible=value))
    assert response.status_code == 400 and list(response.data) == ['streaming_possible']
    assert state(record)[0] == 'fits'
