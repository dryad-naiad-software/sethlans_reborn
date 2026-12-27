# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: an Unreal piece that fails on one machine is retried only where it can still fit (RT-5, RT-6).
"""

from datetime import timedelta

import pytest
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from workers.models import Job, JobFailure, UnrealMeasurement, Worker
from workers.services import job_retry, retry_sweep
from workers.services.machine_sweep import ensure_for_worker
from workers.services.worker_locks import lock_workers

from .fits_nowhere_helpers import dnf_record
from .job_retry_helpers import error_of, fail_on, state
from .machine_test_helpers import render_job
from .unreal_helpers import gpu_memory as stored_gpu_memory
from .unreal_helpers import unreal_asset
from .unreal_pilot_helpers import claim, fits_record, ready_worker, settings

pytestmark = pytest.mark.django_db


@pytest.fixture
def farm(worker_with_token, make_worker_client):
    """An Unreal asset, machine A (claims and fails) and machine B, both ready; B has no record yet."""
    asset = unreal_asset()
    a, a_client = worker_with_token
    ready_worker(a)
    b, b_client, _token = make_worker_client('rt-unreal-b')
    ready_worker(b)
    return asset, (a, a_client), (b, b_client)


def _piece(asset, a, name='MtRetry', **settings_overrides):
    """A QUEUED piece that A fits."""
    job = render_job(asset, name, render_settings=settings(**settings_overrides) if settings_overrides else None)
    fits_record(asset, job.unreal_target_sha256, a)
    return job


def _fail_a(farm, job):
    _asset, (a, a_client), _b = farm
    fail_on(a, a_client, job, 'crash')


class TestAtTheFailure:
    def test_the_only_other_pair_does_not_fit(self, farm):
        """RT-5: a failure on the only ``fits`` machine, the other pair ``does_not_fit``, is ERROR at once."""
        asset, (a, a_client), (b, _b_client) = farm
        job = _piece(asset, a)
        dnf_record(asset, job.unreal_target_sha256, b)
        fail_on(a, a_client, job, 'crash')
        assert state(job)[0] == 'ERROR'
        assert error_of(job) == "Failed on 1 machine: crash; no other machine is available to retry it on."

    @pytest.mark.parametrize('fields', [{'last_seen': timezone.now() - timedelta(seconds=91)}, {'hold': 'in_use'}],
                             ids=['seen-91-s-ago', 'held'])
    def test_the_other_machine_must_be_available(self, farm, fields):
        """RT-5: a fitting machine that is offline or held does not count at the failure."""
        asset, (a, a_client), (b, _b_client) = farm
        job = _piece(asset, a)
        fits_record(asset, job.unreal_target_sha256, b)
        Worker.objects.filter(pk=b.pk).update(**fields)
        fail_on(a, a_client, job, 'crash')
        assert state(job)[0] == 'ERROR'

    def test_a_pair_not_tried_yet_counts(self, farm):
        """RT-5: another machine whose pair has no record yet can still take the retry."""
        asset, (a, a_client), (b, b_client) = farm
        job = _piece(asset, a)
        fail_on(a, a_client, job, 'crash')
        assert state(job)[0] == 'QUEUED'
        assert claim(b_client, job, b).status_code == 409  # untested by B (MT), not refused as failed


class TestSweep:
    def _retried(self, farm):
        """A piece A failed that B still fits, queued again."""
        asset, (a, _client), (b, _b_client) = farm
        job = _piece(asset, a)
        record = fits_record(asset, job.unreal_target_sha256, b)
        _fail_a(farm, job)
        assert state(job)[0] == 'QUEUED'
        return job, record

    def test_a_retry_that_lost_its_last_pair_becomes_error(self, farm):
        """RT-6: the retry term finds it although its key still has a ``fits`` record (the failed machine's)."""
        _asset, (a, _), (b, _b_client) = farm
        job, record = self._retried(farm)
        UnrealMeasurement.objects.filter(pk=record.pk).update(verdict='does_not_fit')
        ensure_for_worker(b.pk)
        assert state(job)[0] == 'ERROR'
        assert error_of(job) == "Failed on 1 machine: crash; no other machine is available to retry it on."

    def test_a_disabled_last_machine_ends_it(self, farm):
        """RT-6: the last other worker disabled counts as lost."""
        _asset, (a, _), (b, _b_client) = farm
        job, _record = self._retried(farm)
        Worker.objects.filter(pk=b.pk).update(disabled_at=timezone.now())
        ensure_for_worker(a.pk)
        assert state(job)[0] == 'ERROR'

    def test_an_offline_or_held_machine_does_not_end_it(self, farm):
        """RT-6: the sweep keeps a retry whose machine is only offline or held; the machine claims it when it is back."""
        _asset, (a, _), (b, b_client) = farm
        job, _record = self._retried(farm)
        Worker.objects.filter(pk=b.pk).update(hold='paused', last_seen=timezone.now() - timedelta(minutes=10))
        ensure_for_worker(a.pk)
        assert state(job)[0] == 'QUEUED'
        Worker.objects.filter(pk=b.pk).update(hold=None, last_seen=timezone.now())
        assert claim(b_client, job, b).status_code == 200

    @pytest.mark.parametrize('gpu_memory, ends', [
        (stored_gpu_memory(32607, source='override'), 'ERROR'), ({}, 'QUEUED'),
    ], ids=['size-set-by-hand', 'no-reading-just-now'])
    def test_a_machine_without_a_card_reading(self, farm, gpu_memory, ends):
        """#751: a missing reading comes back; a card size set by hand never becomes one, so nothing waits for it."""
        _asset, (a, _), (b, _b_client) = farm
        job, _record = self._retried(farm)
        Worker.objects.filter(pk=b.pk).update(gpu_memory=gpu_memory)
        ensure_for_worker(a.pk)
        assert state(job)[0] == ends

    def test_a_pair_that_recovers_before_the_locked_recheck_keeps_the_job(self, farm, monkeypatch):
        """RT-6 step 3: an admin retry between the read and the locked re-check leaves it QUEUED."""
        _asset, (a, _), (b, _b_client) = farm
        job, record = self._retried(farm)
        UnrealMeasurement.objects.filter(pk=record.pk).update(verdict='does_not_fit')
        real = retry_sweep.other_machine_exists_many

        def confirmed_then_retried(jobs, **kwargs):
            found = real(jobs, **kwargs)
            UnrealMeasurement.objects.filter(pk=record.pk).update(verdict='fits')
            return found

        monkeypatch.setattr(retry_sweep, 'other_machine_exists_many', confirmed_then_retried)
        ensure_for_worker(a.pk)
        assert state(job)[0] == 'QUEUED'

    def test_the_stop_refuses_after_the_worker_locks(self, farm):
        """RT-6 step 3: the stop is its own transaction, never after ``lock_workers``."""
        job, _record = self._retried(farm)
        with transaction.atomic():
            lock_workers()
            with pytest.raises(RuntimeError):
                retry_sweep.stop_project(job.asset.project_id, [job.pk])

    def test_paging_goes_past_jobs_that_still_have_a_machine_and_stops_at_twenty(self, farm):
        """RT-6: 25 older retries with a machine do not hide 25 newer ones that lost theirs; 20 stop per sweep."""
        asset, (a, _), (b, _b_client) = farm
        base = timezone.now() - timedelta(hours=1)
        keep = _piece(asset, a, 'MtTemplateKeep')
        fits_record(asset, keep.unreal_target_sha256, b)
        lost = _piece(asset, a, 'MtTemplateLost', preset='/Game/P/Lost.Lost')
        dnf_record(asset, lost.unreal_target_sha256, b)
        for index in range(25):
            kept = Job.objects.create(**self._copy(keep, f'MtKeep{index:02d}', base + timedelta(seconds=index)))
            gone = Job.objects.create(**self._copy(lost, f'MtLost{index:02d}', base + timedelta(minutes=5, seconds=index)))
            JobFailure.objects.bulk_create([JobFailure(job=kept, worker=a, worker_name=a.name),
                                            JobFailure(job=gone, worker=a, worker_name=a.name)])
        ensure_for_worker(b.pk)
        stopped = Job.objects.filter(name__startswith='MtLost', status='ERROR').count()
        assert (stopped, Job.objects.filter(name__startswith='MtKeep', status='QUEUED').count()) == (20, 25)

    @staticmethod
    def _copy(job, name, queued_at):
        return {'name': name, 'asset': job.asset, 'output_file_pattern': job.output_file_pattern,
                'render_settings': job.render_settings, 'start_frame': 1, 'end_frame': 1, 'queued_at': queued_at}

    def test_the_confirm_step_costs_no_query_per_job(self, farm):
        """RT-6 step 2: ``other_machine_exists_many`` reads once per term for the whole page."""
        asset, (a, _), (b, _b_client) = farm
        piece = _piece(asset, a)
        fits_record(asset, piece.unreal_target_sha256, b)

        def queries(count):
            for index in range(count):
                extra = Job.objects.create(**self._copy(piece, f'MtMany{count}x{index}', timezone.now()))
                JobFailure.objects.create(job=extra, worker=a, worker_name=a.name)
            jobs = list(Job.objects.filter(name__startswith=f'MtMany{count}x').select_related(
                'asset__project', 'sequence_submission'))
            with CaptureQueriesContext(connection) as ctx:
                assert job_retry.other_machine_exists_many(jobs) == {job.pk for job in jobs}
            return len(ctx)

        assert queries(2) == queries(8)
