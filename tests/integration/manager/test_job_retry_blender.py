# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: a Blender job that fails on one machine is retried on another (RT-3, RT-4, RT-5, RT-9).
"""

from datetime import timedelta

import pytest
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from workers.models import Animation, Job, JobFailure, Worker
from workers.services.job_retry import record_failure

from .job_retry_helpers import (
    JOBS, POLL, blender_job, blender_worker, error_of, fail_on, failure_rows, patch_error, state,
)
from .priority_helpers import ANIMATIONS, animation_body
from .unreal_pilot_helpers import claim

pytestmark = pytest.mark.django_db
FAILED_HERE = "This job failed on this machine; it is retried on another one."


def _poll(client):
    resp = client.get(JOBS, POLL)
    assert resp.status_code == 200, resp.data
    return resp.data


def _poll_queries(client):
    with CaptureQueriesContext(connection) as ctx:
        _poll(client)
    return len(ctx)


class TestRetry:
    def test_error_requeues_and_the_machine_never_gets_it_again(self, make_worker_client, admin_client, asset):
        """RT-3, RT-4: one failure row, the retry text, the report kept; only another machine can take it."""
        a, a_client = blender_worker(make_worker_client, 'rt-a')
        b, b_client = blender_worker(make_worker_client, 'rt-b')
        job, other = blender_job(asset), blender_job(asset, 'RetryOther')

        fail_on(a, a_client, job, 'out of memory')

        assert state(job) == ('QUEUED', None)
        assert failure_rows(job) == [(a.name, 'machine')]
        job.refresh_from_db()
        assert job.error_message == f"Failed on {a.name}: out of memory. Retry 1 of 2 on another machine."
        assert job.last_output == 'log of out of memory'
        assert job.started_at is None and job.completed_at is None
        assert [row['name'] for row in _poll(a_client)] == ['RetryOther']
        assert claim(a_client, job, a).status_code == 409
        assert claim(a_client, job, a).data['error'] == FAILED_HERE
        assert {row['name'] for row in _poll(admin_client)} == {job.name, other.name}
        assert claim(b_client, job, b).status_code == 200

    def test_failed_on_and_retry_count_cost_no_query_per_job(self, make_worker_client, admin_client, asset):
        """RT-9: ``retry_count`` and ``failed_on`` come from one prefetch; a worker's own poll gets null."""
        a, a_client = blender_worker(make_worker_client, 'rt-a')
        _c, c_client = blender_worker(make_worker_client, 'rt-c')
        first = blender_job(asset, 'RetryFirst')
        fail_on(a, a_client, first)
        _poll(admin_client)  # the session's own first-request queries
        before = (_poll_queries(admin_client), _poll_queries(c_client))
        for index in range(4):
            extra = blender_job(asset, f'RetryMore{index}')
            JobFailure.objects.create(job=extra, worker=a, worker_name=a.name)
            JobFailure.objects.create(job=extra, worker=None, worker_name='gone')
        assert (_poll_queries(admin_client), _poll_queries(c_client)) == before  # admin and worker polls
        by_name = {row['name']: row for row in _poll(admin_client)}
        assert (by_name['RetryFirst']['retry_count'], by_name['RetryFirst']['failed_on']) == (1, [a.name])
        assert by_name['RetryMore0']['failed_on'] == [a.name, 'gone']
        assert by_name['RetryFirst']['routing_note'] == f"Retry 1 of 2: waiting for a machine other than {a.name}."
        assert _poll(c_client)[0]['failed_on'] is None

    def test_the_third_failure_is_error_and_so_is_the_animation(
            self, make_worker_client, admin_client, project, asset):
        """RT-3: ERROR on the third machine, naming all three; the parent follows only then."""
        workers = [blender_worker(make_worker_client, f'rt-{name}') for name in 'abc']
        resp = admin_client.post(ANIMATIONS, animation_body(project, asset, start_frame=1, end_frame=1), format='json')
        assert resp.status_code == 201, resp.data
        job = Job.objects.get(animation_id=resp.data['id'])

        for worker, client in workers[:2]:
            fail_on(worker, client, job)
            assert Animation.objects.get(pk=resp.data['id']).status != 'ERROR'
        fail_on(*workers[2], job, 'third')

        names = [worker.name for worker, _client in workers]
        assert state(job)[0] == 'ERROR'
        assert error_of(job) == f"Failed on {names[0]}, {names[1]} and {names[2]}: third"
        assert Animation.objects.get(pk=resp.data['id']).status == 'ERROR'


class TestAnotherMachine:
    CASES = {
        'online-and-free': (0, None, 'accepted', False, True),
        'seen-89-s-ago': (89, None, 'accepted', False, True),
        'seen-91-s-ago': (91, None, 'accepted', False, False),
        'pending': (0, None, 'pending', False, False),
        'disabled': (0, None, 'accepted', True, False),
        'paused': (0, 'paused', 'accepted', False, False),
        'outside-hours': (0, 'outside_hours', 'accepted', False, False),
        'in-use': (0, 'in_use', 'accepted', False, False),
    }

    @pytest.mark.parametrize('case', CASES, ids=list(CASES))
    def test_only_an_available_worker_counts(self, make_worker_client, asset, case):
        """RT-5: online, accepted, enabled and not held is another machine; nothing else is."""
        seen_ago, hold, approval, disabled, requeued = self.CASES[case]
        a, a_client = blender_worker(make_worker_client, 'rt-a')
        blender_worker(make_worker_client, 'rt-c', seen_ago=seen_ago, hold=hold, approval=approval,
                       disabled_at=timezone.now() if disabled else None)
        job = blender_job(asset)

        fail_on(a, a_client, job, 'boom')

        assert state(job)[0] == ('QUEUED' if requeued else 'ERROR')
        if not requeued:
            assert error_of(job) == f"Failed on {a.name}: boom; no other machine is available to retry it on."

    def test_two_machines_that_both_failed_it_end_it(self, make_worker_client, asset):
        """RT-5: with every other machine failed, the second failure is ERROR at once."""
        a, a_client = blender_worker(make_worker_client, 'rt-a')
        b, b_client = blender_worker(make_worker_client, 'rt-b')
        job = blender_job(asset)
        fail_on(a, a_client, job)
        assert state(job)[0] == 'QUEUED'
        fail_on(b, b_client, job)
        assert state(job)[0] == 'ERROR'
        assert error_of(job) == f"Failed on {a.name} and {b.name}: boom; no other machine is available to retry it on."

    def test_a_queued_retry_waits_when_the_other_machine_goes_away(self, make_worker_client, asset):
        """RT-5: the availability rule applies at the failure only; a queued retry waits and C takes it back."""
        a, a_client = blender_worker(make_worker_client, 'rt-a')
        c, c_client = blender_worker(make_worker_client, 'rt-c')
        job = blender_job(asset)
        fail_on(a, a_client, job)
        Worker.objects.filter(pk=c.pk).update(hold='paused', last_seen=timezone.now() - timedelta(minutes=5))
        assert state(job)[0] == 'QUEUED'
        Worker.objects.filter(pk=c.pk).update(hold=None, last_seen=timezone.now())
        assert claim(c_client, job, c).status_code == 200

    def test_a_single_worker_fails_the_job_at_once(self, make_worker_client, asset):
        """RT-5: no other machine at all is ERROR at the first failure."""
        a, a_client = blender_worker(make_worker_client, 'rt-a')
        job = blender_job(asset)
        fail_on(a, a_client, job)
        assert state(job)[0] == 'ERROR'

    def test_an_admin_patch_error_is_not_retried(self, admin_client, asset):
        """RT-3 applies to the assigned worker's report only."""
        job = blender_job(asset, status='RENDERING')
        assert patch_error(admin_client, job).status_code == 200
        assert state(job)[0] == 'ERROR' and not JobFailure.objects.filter(job=job).exists()


class TestTexts:
    def test_an_empty_error_leaves_no_stray_punctuation(self, make_worker_client, asset):
        """RT-3, RT-5: with no reported error every text reads cleanly."""
        a, a_client = blender_worker(make_worker_client, 'rt-a')
        b, b_client = blender_worker(make_worker_client, 'rt-b')
        c, c_client = blender_worker(make_worker_client, 'rt-c')
        job = blender_job(asset)
        fail_on(a, a_client, job, '')
        assert error_of(job) == f"Failed on {a.name}. Retry 1 of 2 on another machine."
        fail_on(b, b_client, job, '')
        assert error_of(job) == f"Failed on {b.name}. Retry 2 of 2 on another machine."
        fail_on(c, c_client, job, '')
        assert error_of(job) == f"Failed on {a.name}, {b.name} and {c.name}."
        lone = blender_job(asset, 'RetryLone')
        Worker.objects.exclude(pk=a.pk).update(disabled_at=timezone.now())
        fail_on(a, a_client, lone, '')
        assert error_of(lone) == f"Failed on {a.name}; no other machine is available to retry it on."

    def test_the_report_is_not_changed_by_the_write(self, make_worker_client, asset):
        """RT-3: ``record_failure`` leaves the caller's ``changes`` alone (a lock retry runs the write again)."""
        a, a_client = blender_worker(make_worker_client, 'rt-a')
        job = blender_job(asset)
        claim(a_client, job, a)
        changes = {'status': 'ERROR', 'error_message': 'boom'}
        with transaction.atomic():
            locked = Job.objects.select_for_update().get(pk=job.pk)
            stored = record_failure(locked, a, changes)
        assert changes == {'status': 'ERROR', 'error_message': 'boom'}
        assert stored is not changes and stored['error_message'].startswith(f"Failed on {a.name}: boom;")


def test_an_admin_patch_back_to_queued_starts_fresh(make_worker_client, admin_client, asset):
    """RT-7, #509: ``PATCH status=QUEUED`` is a full requeue: no assignee, the failure rows gone, claimable again."""
    a, a_client = blender_worker(make_worker_client, 'rt-a')
    job = blender_job(asset)
    fail_on(a, a_client, job)
    resp = admin_client.patch(f'{JOBS}{job.pk}/', {'status': 'QUEUED'}, format='json')
    assert resp.status_code == 200, resp.data
    assert (resp.data['retry_count'], resp.data['failed_on']) == (0, [])
    assert failure_rows(job) == []
    stored = Job.objects.get(pk=job.pk)
    assert (stored.assigned_worker_id, stored.started_at, stored.completed_at) == (None, None, None)
    assert claim(a_client, job, a).status_code == 200
