# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests for the estimates of an Unreal sequence version (#857): pieces of unequal length.

The made-up sequence gives two pieces, 10 frames and 4 frames; a piece's work is its frames with
the lead-in.
"""

from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from workers.models import Job, JobStatus

from .submission_helpers import SUBMISSIONS, done_discovery, finish_discovery, pieces_of, submit

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('fixed_clock')]


@pytest.fixture
def discovered(admin_client, unreal, worker_with_token):
    done_discovery(admin_client, unreal, *worker_with_token)
    return unreal


def _set(job, status, started_ago, seconds=None, **fields):
    started = timezone.now() - timedelta(seconds=started_ago)
    ended = None if seconds is None else started + timedelta(seconds=seconds)
    Job.objects.filter(pk=job.pk).update(status=status, started_at=started, completed_at=ended, **fields)


def _under_way(submission, lead_in=0):
    """The 10-frame piece took 1,000 s; the 4-frame piece (and ``lead_in``) started 100 s ago."""
    long, short = pieces_of(submission)
    _set(long, JobStatus.DONE, 5000, 1000)
    _set(short, JobStatus.RENDERING, 100, unreal_lead_in_frames=lead_in)
    return long, short


def _left(client, submission):
    detail = client.get(f'{SUBMISSIONS}{submission.pk}/').data['estimated_seconds_left']
    rows = client.get(SUBMISSIONS).data['results']
    assert next(row for row in rows if row['id'] == submission.pk)['estimated_seconds_left'] == detail
    return detail


@pytest.mark.parametrize('lead_in, left, percent', [(0, 300, 25), (16, 1800, 5)], ids=['plain', 'lead-in'])
def test_unequal_pieces_are_weighed_by_their_frames(admin_client, discovered, lead_in, left, percent):
    """#857: 100 s a frame: 400 s for 4 frames, 2,000 s with 16 frames of lead-in, less the 100 s gone."""
    submission, _ = submit(admin_client, discovered)
    _long, short = _under_way(submission, lead_in)
    assert _left(admin_client, submission) == left
    assert admin_client.get(f'/api/jobs/{short.pk}/').data['estimated_percent'] == percent


def test_a_sound_job_is_no_piece(admin_client, discovered):
    """#857: a finished, a running or a waiting sound job changes nothing and has no percentage."""
    submission, _ = submit(admin_client, discovered)
    _long, short = _under_way(submission)
    sounds = list(Job.objects.filter(sequence_submission=submission, unreal_kind='audio').order_by('pk'))
    assert len(sounds) == 2
    _set(sounds[0], JobStatus.DONE, 90000, 80000)
    _set(sounds[1], JobStatus.RENDERING, 100)
    assert _left(admin_client, submission) == 300
    assert admin_client.get(f'/api/jobs/{sounds[1].pk}/').data['estimated_percent'] is None

    _set(short, JobStatus.DONE, 500, 400)
    assert _left(admin_client, submission) is None  # only the sound still runs


def test_no_number_while_the_shots_are_read_or_the_memory_is_tested(admin_client, unreal, worker_with_token):
    """#857: discovery and the memory test come first; their own jobs are never the render's pieces."""
    early, _ = submit(admin_client, unreal)
    assert early.status == 'DISCOVERING' and _left(admin_client, early) is None
    assert finish_discovery(*worker_with_token, early.discovery).status_code == 200
    tests = Job.objects.filter(unreal_kind='pilot')
    assert tests.exists()
    for job in tests:
        _set(job, JobStatus.RENDERING, 100)
    assert _left(admin_client, early) is None


def test_the_running_jobs_of_one_or_twenty_versions_cost_the_same(admin_client, discovered, make_worker_client):
    """#878: one machine on a sequence piece or twenty, each of its own version: the same number of queries."""
    counts = []
    for upto in (1, 20):
        for number in range(1 if upto == 20 else 0, upto):
            worker, _client, _token = make_worker_client(f'host-{number}')
            _long, short = _under_way(submit(admin_client, discovered)[0])
            Job.objects.filter(pk=short.pk).update(assigned_worker=worker)
        admin_client.get('/api/heartbeat/')
        with CaptureQueriesContext(connection) as queries:
            rows = admin_client.get('/api/heartbeat/').data
        jobs = [job for row in rows for job in row['running_jobs']]
        assert [job['estimated_percent'] for job in jobs] == [25] * upto
        assert all(job['piece'] for job in jobs)
        counts.append(len(queries))
    assert counts[0] == counts[1]


def test_a_list_costs_the_same_for_one_and_twenty(admin_client, discovered):
    """#857: one version or twenty, each rendering, the same number of queries."""
    counts = []
    for upto in (1, 20):
        for _ in range(1 if upto == 20 else 0, upto):
            _under_way(submit(admin_client, discovered)[0])
        admin_client.get(SUBMISSIONS)
        with CaptureQueriesContext(connection) as queries:
            rows = admin_client.get(SUBMISSIONS).data['results']
        assert [row['estimated_seconds_left'] for row in rows] == [300] * upto
        counts.append(len(queries))
    assert counts[0] == counts[1]
