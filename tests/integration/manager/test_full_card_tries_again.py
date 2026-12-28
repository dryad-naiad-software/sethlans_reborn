# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: a render that filled the graphics card waits for that machine's new memory test (#788).

``failure_kind="card_full"`` after a memory report that turned the machine's result: the job goes back to the queue
once per machine without a counted try, and ends when no machine can take it any more.
"""

from datetime import timedelta

import pytest
from django.utils import timezone

from workers.models import Job, JobFailure, Project, UnrealMeasurement, Worker
from workers.services.machine_sweep import ensure_for_worker
from workers.views import stuck_jobs

from .fits_nowhere_helpers import dnf_record, error_of, go_offline
from .job_retry_helpers import JOBS, blender_job, blender_worker, fail_on, failure_rows, patch_error, state
from .machine_test_helpers import heartbeat, pair_record, render_job
from .memory_report_helpers import accepted, contention, keyed_record, rendering_render, self_spill
from .streaming_helpers import FORCE_KEY, SECOND_PEAK, post, second_body, streaming_text
from .unreal_helpers import unreal_asset
from .unreal_pilot_helpers import claim, fits_record, pilots, ready_worker

pytestmark = pytest.mark.django_db

WAITS = ("The graphics card's memory was full. The job waits for a new memory test on that computer or for another "
         "computer.")
ENDS = "The graphics card's memory was full, and no computer of the farm can render this now: Unreal render failed."
COUNTED = "Failed on 1 machine: Unreal render failed.; no other machine is available to retry it on."


@pytest.fixture
def farm(worker_with_token):
    """``(rendering job, its result, worker, client)``: the only machine."""
    worker, client = worker_with_token
    job, record = rendering_render(unreal_asset(), ready_worker(worker), client)
    return job, record, worker, client


@pytest.fixture
def other(make_worker_client):
    worker, client, _token = make_worker_client('full-other')
    return ready_worker(worker), client


def _full(client, job):
    resp = patch_error(client, job, 'Unreal render failed.', failure_kind='card_full')
    assert resp.status_code == 200, resp.data


def _fill(client, job, record):
    """The report turns the result and asks for the second test, then the render ends."""
    accepted(client, job, self_spill(record, streaming_possible=True), result='retest_due')
    _full(client, job)


def _second_test(farm, capture, verdict):
    job, _record, worker, client = farm
    heartbeat(client, worker, capture)
    [pilot] = pilots(job.asset)
    assert pilot.render_settings[FORCE_KEY] is True
    return post(client, worker, pilot, second_body(verdict), capture)


class TestTheOnlyMachine:

    def test_waits_uncounted_and_renders_with_streaming(self, farm, admin_client, django_capture_on_commit_callbacks):
        """#788: also nobody else gets it while the test is due or runs."""
        job, record, worker, client = farm
        queued_at = Job.objects.get(pk=job.pk).queued_at
        _fill(client, job, record)
        assert (state(job), error_of(job)) == (('QUEUED', None), WAITS)
        assert failure_rows(job) == [(worker.name, 'card_full')]
        assert Job.objects.get(pk=job.pk).queued_at == queued_at
        data = admin_client.get(f'{JOBS}{job.pk}/').data
        assert (data['retry_count'], data['failed_on']) == (0, [])
        assert data['routing_note'] == "The graphics card's memory was full. Waiting for memory tests on 1 machine(s)."
        assert claim(client, job, worker).status_code == 409
        _second_test(farm, django_capture_on_commit_callbacks, 'fits')
        assert claim(client, job, worker).status_code == 200

    def test_does_not_fit_with_streaming_either(self, farm, django_capture_on_commit_callbacks):
        """#788: it ends with the text of a render that fits nowhere."""
        job, record, _worker, client = farm
        _fill(client, job, record)
        second = _second_test(farm, django_capture_on_commit_callbacks, 'does_not_fit')
        assert state(job)[0] == 'ERROR'
        assert error_of(job) == streaming_text(second.gpu_total_mb, SECOND_PEAK)

    def test_the_second_full_card_counts(self, farm, django_capture_on_commit_callbacks):
        """#788: once per machine, so nothing can loop, even when its result is open again."""
        job, record, worker, client = farm
        _fill(client, job, record)
        fits_record(job.asset, job.unreal_target_sha256, worker)
        assert claim(client, job, worker).status_code == 200
        newer = UnrealMeasurement.objects.get(worker=worker, current=True)
        accepted(client, job, self_spill(newer, streaming_possible=True), result='retest_due')
        _full(client, job)
        assert failure_rows(job) == [(worker.name, 'card_full'), (worker.name, 'machine')]
        assert (state(job)[0], error_of(job)) == ('ERROR', COUNTED)

    def test_a_manual_requeue_clears_the_mark(self, farm, admin_client):
        """#788"""
        job, record, _worker, client = farm
        _fill(client, job, record)
        Job.objects.filter(pk=job.pk).update(status='ERROR')
        assert admin_client.post(f'{JOBS}{job.pk}/requeue/').status_code == 200
        assert failure_rows(job) == []

    def test_a_worker_that_dies_after_its_report(self, farm, monkeypatch, django_capture_on_commit_callbacks):
        """#788: the job comes back by the usual way without a mark, and the second test still follows."""
        job, record, worker, client = farm
        accepted(client, job, self_spill(record, streaming_possible=True), result='retest_due')
        go_offline(worker)
        Job.objects.filter(pk=job.pk).update(started_at=timezone.now() - timedelta(hours=1))
        monkeypatch.setattr(stuck_jobs, '_last_stuck_check', float('-inf'))
        assert stuck_jobs.requeue_stuck_jobs() == 1
        assert state(job) == ('QUEUED', None) and failure_rows(job) == []
        _second_test(farm, django_capture_on_commit_callbacks, 'fits')
        assert claim(client, job, worker).status_code == 200


class TestIsTheResultOpen:

    @pytest.mark.parametrize('make, result', [
        (None, None),
        (lambda record: contention(record, streaming_possible=True), 'fits'),
        (self_spill, 'does_not_fit'),
    ], ids=['no-report', 'another-program', 'streaming-cannot-help'])
    def test_not_open_is_a_counted_failure(self, farm, make, result):
        """#788"""
        job, record, worker, client = farm
        if make is not None:
            accepted(client, job, make(record), result=result)
        _full(client, job)
        assert failure_rows(job) == [(worker.name, 'machine')]
        assert (state(job)[0], error_of(job)) == ('ERROR', COUNTED)

    def _change(self, farm, change):
        """``change`` the machine's results between the report and the error; the job's failure kinds."""
        job, record, worker, client = farm
        accepted(client, job, self_spill(record, streaming_possible=True), result='retest_due')
        change(job, record, worker)
        _full(client, job)
        return [kind for _name, kind in failure_rows(job)]

    def test_a_newer_result_that_fits_is_kept_and_gives_the_job_back_at_once(self, farm):
        """#788: another job of the version was faster; its result must not be tested again."""
        job, _record, worker, client = farm
        assert self._change(farm, lambda *_: fits_record(job.asset, job.unreal_target_sha256, worker)) == ['card_full']
        newer = UnrealMeasurement.objects.get(worker=worker, current=True)
        assert (newer.verdict, newer.stale_reason) == ('fits', '')
        assert claim(client, job, worker).status_code == 200

    def test_a_test_that_runs_right_now(self, farm):
        """#788"""
        def testing(job, record, worker):
            UnrealMeasurement.objects.filter(pk=record.pk).update(current=False)
            pair_record(job.asset, job.unreal_target_sha256, worker, pilot='RENDERING')
        assert self._change(farm, testing) == ['card_full']

    def test_no_result_for_the_console_variables_of_now(self, farm):
        """#788: they changed while the job rendered; the machine tests itself for the new ones."""
        def other_variables(job, _record, _worker):
            Project.objects.filter(pk=job.asset.project_id).update(unreal_overrides_sha256='e' * 64)
        assert self._change(farm, other_variables) == ['card_full']

    def test_a_newer_result_that_does_not_fit(self, farm):
        """#788"""
        def final(job, record, worker):
            UnrealMeasurement.objects.filter(pk=record.pk).update(current=False)
            dnf_record(job.asset, job.unreal_target_sha256, worker)
        assert self._change(farm, final) == ['machine']


class TestTwoMachines:

    def test_the_other_one_takes_it_meanwhile(self, farm, other):
        """#788"""
        job, record, _worker, client = farm
        fits_record(job.asset, job.unreal_target_sha256, other[0])
        _fill(client, job, record)
        assert claim(other[1], job, other[0]).status_code == 200

    def test_counted_failures_stay_counted(self, farm, other):
        """#788: the free return is no new start for the count."""
        job, record, worker, client = farm
        gone = Worker.objects.create(hostname='full-gone', disabled_at=timezone.now())
        for each in (gone, other[0]):
            JobFailure.objects.create(job=job, worker=each, worker_name=each.name, kind='machine')
        _fill(client, job, record)
        assert state(job)[0] == 'QUEUED'
        fits_record(job.asset, job.unreal_target_sha256, worker)
        assert claim(client, job, worker).status_code == 200
        _full(client, job)
        assert state(job)[0] == 'ERROR' and error_of(job).startswith('Failed on 3 machines: ')

    @pytest.fixture
    def lost(self, farm, other):
        """The first machine does not fit for good; the second has a result that fits."""
        job, record, worker, client = farm
        fits_record(job.asset, job.unreal_target_sha256, other[0])
        _fill(client, job, record)
        UnrealMeasurement.objects.filter(pk=record.pk).update(current=False)
        dnf_record(job.asset, job.unreal_target_sha256, worker)
        return job

    @pytest.mark.parametrize('refuses', [False, True], ids=['disabled', 'refuses-the-project'])
    def test_a_result_of_a_machine_that_is_out_keeps_no_job_waiting(self, farm, other, lost, refuses):
        """#788: the fits-nowhere stop does not see it, because a result that fits exists."""
        if refuses:
            other[0].unreal_capabilities = {**other[0].unreal_capabilities, 'refused_assets': [lost.asset_id]}
            other[0].save(update_fields=['unreal_capabilities'])
        else:
            Worker.objects.filter(pk=other[0].pk).update(disabled_at=timezone.now())
        ensure_for_worker(farm[2].pk)
        assert (state(lost)[0], error_of(lost)) == ('ERROR', ENDS)

    def test_a_machine_that_is_only_offline_keeps_it(self, farm, other, lost):
        """#788"""
        go_offline(other[0])
        ensure_for_worker(farm[2].pk)
        assert state(lost)[0] == 'QUEUED'

    def test_a_counted_failure_names_the_reason_first(self, farm, other, lost):
        """#788: as for every retry that lost its last machine."""
        assert fail_on(other[0], other[1], lost, 'crash').status_code == 200
        assert error_of(lost) == "Failed on 1 machine: crash; no other machine is available to retry it on."


class TestOtherJobs:

    def test_a_sound_job(self, farm):
        """#788: no memory test would find the cause; a counted failure."""
        job, record, worker, client = farm
        accepted(client, job, self_spill(record, streaming_possible=True), result='retest_due')
        Job.objects.filter(pk=job.pk).update(unreal_kind='audio')
        _full(client, job)
        assert failure_rows(job) == [(worker.name, 'machine')]

    def test_a_blender_job(self, make_worker_client, asset):
        """#788"""
        worker, client = blender_worker(make_worker_client, 'full-blender')
        job = blender_job(asset)
        fail_on(worker, client, job, failure_kind='card_full')
        assert failure_rows(job) == [(worker.name, 'machine')]

    def test_a_job_that_waits_without_a_mark_is_left_alone(self, farm, other):
        """#788: a render nobody tried yet waits for a machine that is disabled, as before."""
        job, _record, worker, _client = farm
        waiting = render_job(job.asset, name='MtWaiting')
        UnrealMeasurement.objects.filter(worker=worker).update(verdict='does_not_fit')
        keyed_record(job.asset, waiting.unreal_target_sha256, other[0])
        Worker.objects.filter(pk=other[0].pk).update(disabled_at=timezone.now())
        ensure_for_worker(worker.pk)
        assert state(waiting)[0] == 'QUEUED'
