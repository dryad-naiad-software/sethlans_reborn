# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Integration tests: a held sequence version (#785): its ``shots`` jobs, split shots, project card and estimate."""

import pytest

from workers.models import Asset, Job

from ..card_hold_helpers import NOTE, hold
from ..unreal_pilot_helpers import claim, ready_worker
from .sequence_helpers import poll_ids, shots_job_of, start_discovery
from .submission_helpers import SUBMISSIONS, finish_discovery, pieces_of, submit
from .system_helpers import KEPT, OPEN, beat, is_split, unseen

pytestmark = pytest.mark.django_db


def test_reading_the_shots_goes_on(admin_client, unreal, worker_with_token):
    """#785: that start of Unreal opens no graphics card."""
    worker, client = worker_with_token
    ready_worker(worker)
    discovery, _ = start_discovery(admin_client, unreal)
    hold(unreal)
    job = shots_job_of(discovery)
    assert poll_ids(client) == [job.pk]
    assert claim(client, job, worker).status_code == 200


def test_a_split_shot_waits_with_its_version(split_farm, django_capture_on_commit_callbacks):
    """#785: its shots are not given to another system meanwhile, as in a paused project."""
    submission, (win, win_client), (lin, _client) = split_farm
    hold(submission.asset)
    unseen(lin, 11)
    beat(win_client, win, django_capture_on_commit_callbacks)
    assert is_split(submission) == KEPT
    Asset.objects.update(card_hold_since=None)
    beat(win_client, win, django_capture_on_commit_callbacks)
    assert is_split(submission) == OPEN


def test_its_render_is_shown_as_paused_with_the_reason(admin_client, unreal, worker_with_token):
    """#785: on the project's card, without an estimate, and with the reason on the version."""
    submission, _ = submit(admin_client, unreal)
    render = f'/api/projects/{unreal.project_id}/'
    hold(unreal)
    assert admin_client.get(render).data['current_render']['state'] == 'waiting'   # its shots are being read
    assert finish_discovery(*worker_with_token, submission.discovery).status_code == 200
    assert admin_client.get(render).data['current_render']['state'] == 'paused'
    detail = admin_client.get(f'{SUBMISSIONS}{submission.pk}/').data
    assert (detail['routing_note'], detail['estimated_seconds_left']) == (NOTE, None)
    Job.objects.filter(pk=pieces_of(submission)[0].pk).update(status='RENDERING')
    type(submission).objects.filter(pk=submission.pk).update(status='RENDERING')
    assert admin_client.get(render).data['current_render']['state'] == 'rendering'
