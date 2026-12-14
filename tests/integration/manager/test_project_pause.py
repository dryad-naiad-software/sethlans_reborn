# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: project pause and resume (PP-1 to PP-6).

PP-2: the two actions are one conditional update (409 the second time, 404 for
no project) and are admin only.  PP-3, PP-4: a paused project's QUEUED jobs are
not polled and their claim is 409.  PP-5: every job of the project waits, and
a job paused on its own stays paused after Resume.  PP-6: ``is_paused`` and
``project_paused`` are shown and read-only.
"""

import uuid

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from workers.models import ClientKind, Job, JobStatus, Project
from workers.services import client_pairing

from .client_token_helpers import bearer, paired_token
from .job_retry_helpers import JOBS, POLL, blender_job, blender_worker
from .scene_helpers import scene_asset
from .unreal_helpers import BUILD
from .unreal_pilot_helpers import claim

PROJECTS = '/api/projects/'
PAUSED_MESSAGE = 'Project is paused and its jobs cannot be claimed.'


def pause(client, project):
    return client.post(f'{PROJECTS}{project.pk}/pause/', {}, format='json')


def unpause(client, project):
    return client.post(f'{PROJECTS}{project.pk}/unpause/', {}, format='json')


def polled(client):
    return {row['id'] for row in client.get(JOBS, POLL).data}


@pytest.fixture
def node(make_worker_client):
    return blender_worker(make_worker_client, 'node-a')


@pytest.mark.django_db
class TestPauseActions:

    def test_pause_then_unpause(self, admin_client, project):
        """PP-1, PP-2: pause answers 200 with the project, sets the flag and the time; unpause clears the flag."""
        resp = pause(admin_client, project)
        assert (resp.status_code, resp.data['is_paused']) == (200, True)
        project.refresh_from_db()
        assert project.is_paused and project.pause_changed_at is not None
        first = project.pause_changed_at
        resp = unpause(admin_client, project)
        assert (resp.status_code, resp.data['is_paused']) == (200, False)
        project.refresh_from_db()
        assert not project.is_paused and project.pause_changed_at >= first

    def test_pause_twice_is_409(self, admin_client, project):
        """PP-2: the second pause changes no row and answers 409."""
        assert pause(admin_client, project).status_code == 200
        resp = pause(admin_client, project)
        assert (resp.status_code, resp.data) == (409, {'error': 'Project is already paused.'})

    def test_unpause_of_a_running_project_is_409(self, admin_client, project):
        """PP-2: a project that is not paused answers 409 on unpause."""
        resp = unpause(admin_client, project)
        assert (resp.status_code, resp.data) == (409, {'error': 'Project is not paused.'})
        assert Project.objects.get(pk=project.pk).pause_changed_at is None

    def test_unknown_project_is_404(self, admin_client, db):
        """PP-2: a project that does not exist is 404, not 409."""
        assert admin_client.post(f'{PROJECTS}{uuid.uuid4()}/pause/', {}, format='json').status_code == 404

    def test_a_worker_is_refused(self, node, project):
        """PP-2: pause and unpause are admin only (a worker token gets 403)."""
        _worker, client = node
        assert pause(client, project).status_code == 403
        assert unpause(client, project).status_code == 403
        assert not Project.objects.get(pk=project.pk).is_paused

    def test_client_tokens_are_refused(self, admin_user, project):
        """PP-2: a Blender and an Unreal client token get 403 on both actions."""
        blender_token, _ = paired_token(admin_user)
        code, _ = client_pairing.create_code(admin_user, ClientKind.UNREAL)
        unreal = client_pairing.redeem_code(
            code=client_pairing.normalize_code(code), client_kind=ClientKind.UNREAL,
            computer_name='Artist PC', client_version='1.0.0', host_version=BUILD,
        )
        for client in (bearer(blender_token), bearer(unreal.token)):
            assert pause(client, project).status_code == 403
            assert unpause(client, project).status_code == 403
        assert not Project.objects.get(pk=project.pk).is_paused

    def test_a_running_job_is_untouched(self, admin_client, node, project, asset):
        """PP-2: a RENDERING job keeps its worker and status; it can still report DONE."""
        worker, client = node
        job = blender_job(asset)
        assert claim(client, job, worker).status_code == 200
        pause(admin_client, project)
        row = Job.objects.get(pk=job.pk)
        assert (row.status, row.assigned_worker_id) == (JobStatus.RENDERING, worker.pk)
        resp = client.patch(f'{JOBS}{job.pk}/', {'status': 'DONE', 'render_time_seconds': 3}, format='json')
        assert resp.status_code == 200, resp.data
        assert Job.objects.get(pk=job.pk).status == JobStatus.DONE


@pytest.mark.django_db
class TestPausedProjectWaits:

    def test_poll_skips_and_claim_refuses_then_resume_offers(self, admin_client, node, project, asset):
        """PP-3, PP-4, AC-7: paused QUEUED jobs are not polled and not claimable; Resume offers them."""
        worker, client = node
        job = blender_job(asset)
        assert polled(client) == {job.pk}
        pause(admin_client, project)
        assert polled(client) == set()
        resp = claim(client, job, worker)
        assert (resp.status_code, resp.data) == (409, {'error': PAUSED_MESSAGE})
        assert Job.objects.get(pk=job.pk).status == JobStatus.QUEUED
        unpause(admin_client, project)
        assert polled(client) == {job.pk}
        assert claim(client, job, worker).status_code == 200

    def test_another_project_is_not_held(self, admin_client, node, project, asset):
        """PP-3: only the paused project's jobs wait."""
        _worker, client = node
        other = Project.objects.create(name='OtherProject', blender_version=project.blender_version)
        other_asset = scene_asset(other)
        blender_job(asset, 'Held')
        free = blender_job(other_asset, 'Free')
        pause(admin_client, project)
        assert polled(client) == {free.pk}

    def test_a_job_paused_on_its_own_stays_paused(self, admin_client, node, project, asset):
        """PP-5: Resume leaves an individually paused job paused; the others are offered."""
        worker, client = node
        own, plain = blender_job(asset, 'Own'), blender_job(asset, 'Plain')
        assert admin_client.post(f'{JOBS}{own.pk}/pause/').status_code == 200
        pause(admin_client, project)
        # PP-4: the job's own pause check comes first, so its own message wins.
        resp = claim(client, own, worker)
        assert (resp.status_code, resp.data) == (409, {'error': 'Job is paused and cannot be claimed.'})
        unpause(admin_client, project)
        assert Job.objects.get(pk=own.pk).is_paused
        assert polled(client) == {plain.pk}

    def test_new_and_requeued_jobs_wait(self, admin_client, node, project, asset):
        """PP-5: a job made, and a canceled job re-queued, while the project is paused is not polled."""
        _worker, client = node
        old = blender_job(asset, 'Old')
        Job.objects.filter(pk=old.pk).update(status=JobStatus.CANCELED)
        pause(admin_client, project)
        new = blender_job(asset, 'New')
        assert admin_client.post(f'{JOBS}{old.pk}/requeue/').status_code == 200
        assert Job.objects.get(pk=old.pk).status == JobStatus.QUEUED
        assert polled(client) == set()
        unpause(admin_client, project)
        assert polled(client) == {old.pk, new.pk}


@pytest.mark.django_db
class TestDisplay:

    def test_is_paused_is_read_only(self, admin_client, project):
        """PP-1, PP-6: a PATCH carrying is_paused changes nothing."""
        resp = admin_client.patch(f'{PROJECTS}{project.pk}/', {'is_paused': True}, format='json')
        assert (resp.status_code, resp.data['is_paused']) == (200, False)
        assert not Project.objects.get(pk=project.pk).is_paused

    def test_project_paused_on_jobs_is_read_only(self, admin_client, project, asset):
        """PP-6: a job shows project_paused; a PATCH of it is ignored."""
        job = blender_job(asset)
        assert admin_client.get(f'{JOBS}{job.pk}/').data['project_paused'] is False
        pause(admin_client, project)
        assert admin_client.get(f'{JOBS}{job.pk}/').data['project_paused'] is True
        admin_client.patch(f'{JOBS}{job.pk}/', {'project_paused': False}, format='json')
        assert admin_client.get(f'{JOBS}{job.pk}/').data['project_paused'] is True

    def test_job_list_adds_no_query_per_row(self, admin_client, project, asset):
        """PP-6: project_paused comes from the select-related project, so more rows cost no more queries."""
        blender_job(asset, 'One')
        admin_client.get(JOBS)  # warm caches that are not per row
        with CaptureQueriesContext(connection) as few:
            admin_client.get(JOBS)
        for index in range(5):
            blender_job(asset, f'More{index}')
        with CaptureQueriesContext(connection) as many:
            admin_client.get(JOBS)
        assert len(many) == len(few)
