# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: ``POST .../priority/`` on jobs, animations and tiled jobs (PR-6).

Open to persons (an admin, or a user with an approved account; a user's limits are in
tests/integration/manager/accounts); a worker token and a login with no account are refused; a parent sets
its own row and every child, DONE ones included; a job that belongs to a parent is 409 naming the parent; a
standalone job changes; an unknown id is 404.
"""

import pytest

from workers.models import Animation, Job, JobStatus, TiledJob

from .cycles_feature_set_helpers import job_payload
from .priority_helpers import (
    ANIMATIONS, JOBS, TILED_JOBS, animation_body, non_admin_client, priority_url, tiled_body,
)


def _make(admin_client, base, body):
    resp = admin_client.post(base, body, format='json')
    assert resp.status_code == 201, resp.data
    return resp.data['id']


@pytest.mark.django_db
class TestWho:

    def test_non_admin_session_is_403(self, admin_client, asset):
        """PR-6: a login with no account is not a person and is refused."""
        job_id = _make(admin_client, JOBS, job_payload(asset))
        resp = non_admin_client().post(priority_url(JOBS, job_id), {'priority': 3}, format='json')
        assert resp.status_code == 403
        assert Job.objects.get(pk=job_id).priority == 1

    def test_worker_token_is_refused(self, admin_client, worker_with_token, asset):
        """PR-6: a worker token cannot use the action."""
        job_id = _make(admin_client, JOBS, job_payload(asset))
        _worker, client = worker_with_token
        resp = client.post(priority_url(JOBS, job_id), {'priority': 3}, format='json')
        assert resp.status_code == 403
        assert Job.objects.get(pk=job_id).priority == 1

    def test_missing_parent_is_404(self, admin_client):
        """PR-6: an animation that does not exist is 404."""
        resp = admin_client.post(priority_url(ANIMATIONS, 999999), {'priority': 3}, format='json')
        assert resp.status_code == 404

    def test_form_body_is_415(self, admin_client, asset):
        """PR-6: the action takes JSON only."""
        job_id = _make(admin_client, JOBS, job_payload(asset))
        resp = admin_client.post(priority_url(JOBS, job_id), {'priority': 3}, format='multipart')
        assert resp.status_code == 415
        assert Job.objects.get(pk=job_id).priority == 1

    @pytest.mark.parametrize('body', [{}, {'priority': 4}])
    def test_bad_body_is_400(self, admin_client, asset, body):
        """PR-6: a missing or invalid priority is 400 and changes nothing."""
        job_id = _make(admin_client, JOBS, job_payload(asset))
        resp = admin_client.post(priority_url(JOBS, job_id), body, format='json')
        assert resp.status_code == 400 and 'priority' in resp.data
        assert Job.objects.get(pk=job_id).priority == 1


@pytest.mark.django_db
class TestStandaloneJob:

    def test_a_standalone_job_changes(self, admin_client, asset):
        """PR-6: a job of no parent takes the value; a second call with it changes 0."""
        job_id = _make(admin_client, JOBS, job_payload(asset))
        resp = admin_client.post(priority_url(JOBS, job_id), {'priority': 3}, format='json')
        assert (resp.status_code, resp.data) == (200, {'priority': 3, 'updated_jobs': 1})
        assert admin_client.get(f'{JOBS}{job_id}/').data['priority'] == 3
        again = admin_client.post(priority_url(JOBS, job_id), {'priority': 3}, format='json')
        assert again.data == {'priority': 3, 'updated_jobs': 0}


@pytest.mark.django_db
class TestParentCascade:

    @pytest.mark.parametrize('base, model, column, make', [
        (ANIMATIONS, Animation, 'animation_id', lambda p, a: animation_body(p, a)),
        (TILED_JOBS, TiledJob, 'tiled_job_id', lambda p, a: tiled_body(p, a)),
    ])
    def test_parent_sets_itself_and_every_child_done_ones_included(
            self, admin_client, project, asset, base, model, column, make):
        """PR-6: one call sets the parent and all its jobs; updated_jobs counts the children."""
        parent_id = _make(admin_client, base, make(project, asset))
        children = Job.objects.filter(**{column: parent_id})
        total = children.count()
        done = children.first()
        Job.objects.filter(pk=done.pk).update(status=JobStatus.DONE)
        resp = admin_client.post(priority_url(base, parent_id), {'priority': 2}, format='json')
        assert (resp.status_code, resp.data) == (200, {'priority': 2, 'updated_jobs': total})
        assert set(children.values_list('priority', flat=True)) == {2}
        assert Job.objects.get(pk=done.pk).status == JobStatus.DONE
        assert model.objects.get(pk=parent_id).priority == 2
        assert admin_client.get(f'{base}{parent_id}/').data['priority'] == 2

    @pytest.mark.parametrize('base, column, make, label', [
        (ANIMATIONS, 'animation_id', lambda p, a: animation_body(p, a), "animation 'PrioAnim'"),
        (TILED_JOBS, 'tiled_job_id', lambda p, a: tiled_body(p, a), "tiled job 'PrioTiled'"),
    ])
    def test_a_child_job_is_409_naming_its_parent(self, admin_client, project, asset, base, column, make, label):
        """PR-6: a job of a parent is refused and left as it was."""
        parent_id = _make(admin_client, base, make(project, asset))
        child = Job.objects.filter(**{column: parent_id}).first()
        resp = admin_client.post(priority_url(JOBS, child.pk), {'priority': 3}, format='json')
        assert resp.status_code == 409
        assert resp.data['detail'] == f'This job belongs to {label}; set the priority there.'
        assert Job.objects.get(pk=child.pk).priority == 1
