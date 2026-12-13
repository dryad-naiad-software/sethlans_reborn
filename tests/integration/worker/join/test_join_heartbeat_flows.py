# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker-management flows that run on heartbeats, on the join farm (``_harness``): the real manager and the
real worker modules against each other.

AC-4 offline and back online. AC-5 the pause as a hold. AC-8 renaming on either side. The manager's watch
runs one tick at a time with an injected "now" (``worker_watch.run_once``); nothing sleeps.
"""
from datetime import timedelta

from django.utils import timezone

from sethlans_worker_agent import worker_pause
from workers.constants import WORKER_STALENESS_SECONDS
from workers.models import JobStatus, Worker
from workers.services import worker_watch, worker_watch_state


def test_offline_alert_requeue_back_online_and_a_manager_restart_that_raises_nothing(farm):
    """AC-4: the only worker goes silent: one offline alert and its job requeued; its next heartbeat raises "back
    online" and it claims again; a manager restart (the watch's start time) raises nothing and requeues nothing,
    until a later real silence."""
    node = farm.enrolled_node('only', 'render-a')
    job = farm.queue_job()
    assert node.loop_pass() == [job.pk]
    assert Worker.objects.count() == 1  # no other worker to take the job over
    name = node.row['name']

    now = timezone.now()
    worker_watch_state.mark_started(now - timedelta(hours=1))
    worker_watch.run_once(now=now + timedelta(seconds=WORKER_STALENESS_SECONDS + 60))
    assert farm.admin.alerts('worker_offline') == [('worker_offline', name)]
    job.refresh_from_db()
    assert (job.status, job.assigned_worker_id, job.auto_requeue_count) == (JobStatus.QUEUED, None, 1)
    assert node.row['offline_since'] is not None

    assert node.loop_pass() == [job.pk]  # the heartbeat clears it, and the same pass claims again
    assert farm.admin.alerts('worker_online') == [('worker_online', name)]
    assert node.row['offline_since'] is None

    restart = now + timedelta(minutes=30)  # the manager restarts: the watch forgets and starts again
    worker_watch.reset_for_tests()
    worker_watch_state.mark_started(restart)
    worker_watch.run_once(now=restart + timedelta(seconds=10))
    assert len(farm.admin.alerts('worker_offline')) == 1 and len(farm.admin.alerts('worker_online')) == 1
    job.refresh_from_db()
    assert (job.status, job.auto_requeue_count) == (JobStatus.RENDERING, 1)

    worker_watch.run_once(now=restart + timedelta(seconds=WORKER_STALENESS_SECONDS + 60))
    assert len(farm.admin.alerts('worker_offline')) == 2  # past the grace a silent worker is still caught
    job.refresh_from_db()
    assert job.status == JobStatus.QUEUED


def test_pause_shows_as_a_hold_after_one_heartbeat_and_again_after_a_worker_restart(farm):
    """AC-5: Pause on the worker page is saved; the next heartbeat makes the Workers list show PAUSED (hold
    "paused"); after the worker program restarts the saved pause is restored and the registration shows it again."""
    node = farm.enrolled_node('first', 'render-a')
    assert (node.row['hold'], node.row['status']) == (None, 'IDLE')

    assert node.control('pause') == (200, {'status': 'paused'})
    assert node.saved()['paused'] is True and node.status()['paused'] is True
    assert node.beat() is True
    assert (node.row['hold'], node.row['status']) == ('paused', 'PAUSED')

    Worker.objects.update(hold=None)  # the manager forgets it, so only the worker's registration can show it
    node.restart()
    assert worker_pause.is_paused() is True
    node.register()
    assert (node.row['hold'], node.row['status']) == ('paused', 'PAUSED')

    assert node.control('resume') == (200, {'status': 'resumed'})
    assert node.beat() is True
    assert (node.row['hold'], node.row['status']) == (None, 'IDLE')


def test_a_rename_on_either_side_shows_on_the_other_within_one_heartbeat_and_a_taken_name_is_refused(farm):
    """AC-8: a worker-page rename reaches the Workers list, and an admin rename reaches the worker, each within
    one heartbeat; a name another worker uses is refused (409) on the admin side and answered "taken" on the
    worker side, and both sides keep the name they had."""
    first = farm.enrolled_node('first', 'render-a')
    farm.enrolled_node('second', 'render-b')

    assert first.control('rename', {'name': 'stage-one'})[0] == 200
    assert first.status()['renaming_to'] == 'stage-one'
    assert first.beat() is True
    status = first.status()
    assert first.row['name'] == status['worker_name'] == 'stage-one'
    assert (status['renaming_to'], status['name_result']['result']) == (None, 'applied')

    assert farm.admin.rename(first, 'stage-two').status_code == 200
    assert first.beat() is True
    assert first.status()['worker_name'] == first.row['name'] == 'stage-two'

    assert farm.admin.rename(first, 'RENDER-B').status_code == 409
    assert first.control('rename', {'name': 'Render-B'})[0] == 200
    assert first.beat() is True
    status = first.status()
    assert status['name_result']['result'] == 'taken'
    assert (status['worker_name'], first.row['name']) == ('stage-two', 'stage-two')
