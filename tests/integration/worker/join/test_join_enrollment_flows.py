# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker-management flows that begin with enrolling, on the join farm (``_harness``): the real manager
and the real worker modules against each other.

AC-1 enroll, wait, accept, claim. AC-3 Remove. AC-6 Regenerate the key. AC-7 two computers with one hostname.
The units and the API tests prove each half; these prove the halves fit.
"""
import pytest

from sethlans_worker_agent import (
    blender_stop, config, enrollment_client, enrollment_start, manager_state,
)
from workers.models import JobStatus, Worker


def test_a_new_worker_waits_for_accept_then_the_next_poll_claims(farm):
    """AC-1: pending shows the same verify code on the worker page and the manager list, and claims nothing;
    Accept with that code, and the next loop pass claims the queued job."""
    job = farm.queue_job()
    node = farm.node('first', 'render-a')
    assert node.enroll() == enrollment_start.ENROLLED
    node.register()

    row = node.row
    status = node.status()
    assert (row['approval'], status['manager_state']) == ('pending', 'pending')
    assert status['verify_code'] == row['verify_code'] is not None

    assert node.loop_pass() == []  # the loop's gate holds the pending worker back
    job.refresh_from_db()
    assert (job.status, job.assigned_worker_id) == (JobStatus.QUEUED, None)

    farm.admin.accept(node)
    assert node.loop_pass() == [job.pk]
    job.refresh_from_db()
    assert (job.status, str(job.assigned_worker.uuid)) == (JobStatus.RENDERING, node.uuid)
    assert node.status()['verify_code'] is None  # shown only while pending


def test_remove_ends_the_next_heartbeat_with_a_dropped_token_and_not_enrolled(farm):
    """AC-3: after Remove the worker's next heartbeat is a 401, the token is dropped from its saved settings, the
    page says "Not enrolled", the render watcher stops the render without reporting it, and the key alone
    enrolls it again as a new pending worker."""
    node = farm.enrolled_node('first', 'render-a')
    job = farm.queue_job()
    assert node.loop_pass() == [job.pk]

    farm.admin.remove(node)
    job.refresh_from_db()
    assert (job.status, job.assigned_worker_id, job.auto_requeue_count) == (JobStatus.QUEUED, None, 0)  # uncounted

    assert node.beat() is False
    assert not (node.saved()['manager'].get('api_token')) and config.API_TOKEN == ''
    status = node.status()
    assert (status['manager_state'], status['manager_state_text']) == ('not_enrolled', 'Not enrolled')
    answer, killed = node.check_render(job.pk)
    assert (answer, killed) == (blender_stop.NOT_ASSIGNED, [job.pk])

    assert node.enroll() == enrollment_start.ENROLLED
    assert (node.row['approval'], Worker.objects.count()) == ('pending', 1)


def test_regenerate_keeps_the_enrolled_worker_and_a_new_one_needs_the_new_key(farm):
    """AC-6: after Regenerate the enrolled worker keeps heartbeating; a new worker with the old key is refused,
    with the new key it is enrolled and waits for approval."""
    first = farm.enrolled_node('first', 'render-a')
    old_key = farm.key

    new_key = farm.admin.regenerate_key()

    assert first.beat() is True
    assert first.row['approval'] == 'accepted'
    second = farm.node('second', 'render-b')
    with pytest.raises(enrollment_client.InvalidKeyError):
        second.enroll_once(old_key)
    assert Worker.objects.count() == 1
    assert second.enroll(new_key) == enrollment_start.ENROLLED
    second.register()
    assert (second.row['approval'], second.status()['manager_state']) == ('pending', 'pending')


def test_a_second_computer_with_one_hostname_is_its_own_pending_worker(farm):
    """AC-7: two configs, one hostname: the second is "<name> (2)" and pending while the first keeps working;
    a token-less enrollment of the first is refused (409) until Force re-enroll, then it is pending."""
    first = farm.enrolled_node('first', 'render-a')
    second = farm.node('second', 'render-a')
    assert second.enroll() == enrollment_start.ENROLLED
    second.register()

    assert (second.row['name'], second.row['approval']) == ('render-a (2)', 'pending')
    assert second.status()['worker_name'] == 'render-a (2)'
    assert first.beat() is True
    assert (first.row['name'], first.row['approval']) == ('render-a', 'accepted')

    first.lose_token()
    assert first.enroll() == enrollment_start.ENROLL_FAILED  # 409: nothing saved, not retried
    assert manager_state.current() == manager_state.ALREADY_ENROLLED
    assert first.status()['manager_state_text'].startswith('This worker is already enrolled')
    assert (first.row['approval'], first.row['has_token']) == ('accepted', True)

    assert farm.admin.act(first, 'force_reenroll').status_code == 200
    assert first.enroll() == enrollment_start.ENROLLED
    assert (first.row['name'], first.row['approval']) == ('render-a', 'pending')
