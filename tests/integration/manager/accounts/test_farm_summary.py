# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-FS-1: the farm summary: online and busy machines, and the jobs ahead of the caller's first."""
import json
from datetime import timedelta

import pytest
from django.utils import timezone

from workers.models import Job, Project, QueueSetting, Worker
from workers.views import farm as summary_module

from .scope_helpers import HOSTNAME, NAME

pytestmark = pytest.mark.django_db
URL = '/api/farm-summary/'
NOW = timezone.now().replace(microsecond=0)


def _job(asset, name, priority=1, minutes=0, **fields):
    job = Job.objects.create(name=name, asset=asset, output_file_pattern='//o/f_####.png', start_frame=1, end_frame=1,
                             priority=priority, **fields)
    Job.objects.filter(pk=job.pk).update(queued_at=NOW + timedelta(minutes=minutes))
    return job


def _clear(world):
    """No job but the ones a test makes."""
    Job.objects.all().delete()


@pytest.fixture
def queue(world):
    """Ann's first job at Normal, ten minutes in; Bob's jobs around it: four sort before it (the tie goes by id)."""
    _clear(world)
    ann, bob = world.ann_rows.asset, world.bob_rows.asset
    same_time_lower_id = _job(bob, 'Same', 1, 10)
    first = _job(ann, 'AnnFirst', 1, 10)
    _job(ann, 'AnnLater', 1, 30)
    ahead = [_job(bob, 'High', 2, 50), _job(bob, 'Urgent', 3, 60), _job(bob, 'Older', 1, 5), same_time_lower_id]
    behind = [_job(bob, 'Newer', 1, 20), _job(bob, 'Low', 0, 0), _job(bob, 'SameLater', 1, 10)]
    return first, ahead, behind


def test_jobs_ahead_counts_what_sorts_before_the_first_job(world, queue):
    """UR-FS-1: priority first, then age, then id; paused jobs and jobs of paused projects and other states are out."""
    _job(world.bob_rows.asset, 'Paused', 3, 0, is_paused=True)
    _job(world.bob_rows.asset, 'Done', 3, 0, status='DONE')
    answer = world.ann.get(URL).json()
    assert answer['jobs_ahead'] == 4
    Project.objects.filter(pk=world.bob_rows.project.pk).update(is_paused=True)
    assert world.ann.get(URL).json()['jobs_ahead'] == 0  # all of Bob's are in a paused project


def test_jobs_ahead_is_null_without_a_waiting_job(world):
    """UR-FS-1: no queued job of the caller's (a paused one does not count) is null."""
    _clear(world)
    assert world.ann.get(URL).json()['jobs_ahead'] is None
    _job(world.ann_rows.asset, 'Held', 1, 0, is_paused=True)
    assert world.ann.get(URL).json()['jobs_ahead'] is None


def test_jobs_ahead_stops_counting(world, queue, mocker):
    """UR-FS-1: the count stops one past the limit, so a result above it means "more than the limit"."""
    mocker.patch.object(summary_module, 'JOBS_AHEAD_LIMIT', 2)
    assert world.ann.get(URL).json()['jobs_ahead'] == 3
    mocker.patch.object(summary_module, 'JOBS_AHEAD_LIMIT', 4)
    assert world.ann.get(URL).json()['jobs_ahead'] == 4


def test_machines_online_and_busy(world, worker_with_token):
    """UR-FS-1: online uses the staleness window; busy is online with a RENDERING job; no names in the answer."""
    worker, _client = worker_with_token
    Worker.objects.filter(pk=worker.pk).update(name=NAME, hostname=HOSTNAME, last_seen=timezone.now())
    stale = Worker.objects.create(hostname='stale-box', approval='accepted')
    Worker.objects.filter(pk=stale.pk).update(last_seen=timezone.now() - timedelta(hours=2))
    answer = world.ann.get(URL).json()
    assert (answer['machines_online'], answer['machines_busy']) == (1, 0)
    Job.objects.filter(pk=world.ann_rows.job.pk).update(status='RENDERING', assigned_worker=worker)
    Job.objects.filter(pk=world.bob_rows.job.pk).update(status='RENDERING', assigned_worker=stale)
    answer = world.ann.get(URL).json()
    assert (answer['machines_online'], answer['machines_busy']) == (1, 1)
    assert set(answer) == {'machines_online', 'machines_busy', 'jobs_ahead', 'queue_paused'}
    assert NAME.lower() not in json.dumps(answer).lower()


def test_the_page_can_say_the_whole_queue_is_paused(world):
    """UR-FS-2: ``queue_paused`` follows the queue setting."""
    assert world.ann.get(URL).json()['queue_paused'] is False
    setting = QueueSetting.get_instance()
    setting.queue_paused = True
    setting.save()
    assert world.ann.get(URL).json()['queue_paused'] is True


def test_an_admin_and_a_person_may_ask(world):
    """UR-FS-1: any person, an admin included (who else is refused is the route table's)."""
    assert world.admin.get(URL).status_code == 200
    assert world.ann.get(URL).status_code == 200
