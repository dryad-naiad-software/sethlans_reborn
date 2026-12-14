# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: job priorities on the Blender side (PR-2, PR-3, PR-5).

PR-2: a create takes an integer 0-3 only; an update leaves it alone; a client
token may not send it (L-3).  PR-3: the children of an animation (with and
without tiling) and of a tiled job copy the parent's priority.  PR-5: a
worker poll lists Urgent, High, Normal, Low, each oldest first.
"""

from datetime import datetime, timedelta, timezone as dt_timezone

import pytest

from workers.models import Job, TiledJob

from .client_token_helpers import bearer, paired_token
from .cycles_feature_set_helpers import job_payload
from .priority_helpers import ANIMATIONS, JOBS, TILED_JOBS, animation_body, tiled_body
from .scene_helpers import scene_asset

POLL = {'status': 'QUEUED', 'assigned_worker__isnull': 'true', 'available_versions': '4.2.19'}
BASE = datetime(2025, 3, 1, tzinfo=dt_timezone.utc)


@pytest.mark.django_db
class TestCreateAndUpdate:

    def test_create_accepts_a_non_default_level(self, admin_client, asset):
        """PR-2: an integer 0-3 is stored and shown."""
        resp = admin_client.post(JOBS, job_payload(asset, priority=2), format='json')
        assert resp.status_code == 201, resp.data
        assert resp.data['priority'] == 2
        assert Job.objects.get(pk=resp.data['id']).priority == 2

    def test_create_without_priority_is_normal(self, admin_client, asset):
        """PR-1, PR-2: the default is Normal (1)."""
        resp = admin_client.post(JOBS, job_payload(asset), format='json')
        assert (resp.status_code, resp.data['priority']) == (201, 1)

    @pytest.mark.parametrize('value', [4, -1, '1', True, None, 1.5])
    def test_create_refuses_anything_but_an_integer_0_to_3(self, admin_client, asset, value):
        """PR-2: 4, a string, a boolean, null and a float are 400, never coerced."""
        resp = admin_client.post(JOBS, job_payload(asset, priority=value), format='json')
        assert resp.status_code == 400, resp.data
        assert 'priority' in resp.data
        assert not Job.objects.exists()

    @pytest.mark.parametrize('base, make', [
        (JOBS, lambda c, p, a: c.post(JOBS, job_payload(a), format='json')),
        (ANIMATIONS, lambda c, p, a: c.post(ANIMATIONS, animation_body(p, a), format='json')),
        (TILED_JOBS, lambda c, p, a: c.post(TILED_JOBS, tiled_body(p, a), format='json')),
    ])
    @pytest.mark.parametrize('sent', [3, 9])
    def test_patch_of_priority_changes_nothing(self, admin_client, project, asset, base, make, sent):
        """PR-2: a PATCH carrying priority, even an invalid one, answers 200 and is ignored."""
        made = make(admin_client, project, asset)
        assert made.status_code == 201, made.data
        resp = admin_client.patch(f"{base}{made.data['id']}/", {'priority': sent}, format='json')
        assert resp.status_code == 200, resp.data
        assert resp.data['priority'] == 1
        assert admin_client.get(f"{base}{made.data['id']}/").data['priority'] == 1

    def test_client_token_may_not_send_priority(self, admin_user, project):
        """PR-2, L-3: a Blender client token sending priority gets 400 and no job is made."""
        token, _ = paired_token(admin_user)
        asset = scene_asset(project)
        resp = bearer(token).post(JOBS, job_payload(asset, priority=3), format='json')
        assert resp.status_code == 400, resp.data
        assert 'priority' in str(resp.data)
        assert not Job.objects.exists()


@pytest.mark.django_db
class TestChildrenCopyTheParent:

    def test_animation_frames_copy_it(self, admin_client, project, asset):
        """PR-3: every frame job takes the animation's priority."""
        resp = admin_client.post(ANIMATIONS, animation_body(project, asset, priority=2), format='json')
        assert (resp.status_code, resp.data['priority']) == (201, 2)
        children = Job.objects.filter(animation_id=resp.data['id'])
        assert children.count() == 3
        assert set(children.values_list('priority', flat=True)) == {2}

    def test_tiled_animation_tiles_copy_it(self, admin_client, project, asset):
        """PR-3: the tile jobs of a tiled animation take the animation's priority."""
        resp = admin_client.post(ANIMATIONS, animation_body(
            project, asset, priority=3, end_frame=1, tiling_config='2x2',
            render_settings={'render.resolution_x': 640, 'render.resolution_y': 480},
        ), format='json')
        assert resp.status_code == 201, resp.data
        children = Job.objects.filter(animation_id=resp.data['id'])
        assert children.count() == 4
        assert set(children.values_list('priority', flat=True)) == {3}

    def test_tiled_job_tiles_copy_it(self, admin_client, project, asset):
        """PR-3: every tile job takes the tiled job's priority."""
        resp = admin_client.post(TILED_JOBS, tiled_body(project, asset, priority=0), format='json')
        assert (resp.status_code, resp.data['priority']) == (201, 0)
        children = Job.objects.filter(tiled_job_id=resp.data['id'])
        assert children.count() == 4
        assert set(children.values_list('priority', flat=True)) == {0}
        assert TiledJob.objects.get(pk=resp.data['id']).priority == 0

    def test_job_of_an_animation_copies_it_and_ignores_a_sent_value(self, admin_client, project, asset):
        """PR-3: a job created with ``animation`` takes the animation's priority, not the one sent."""
        anim = admin_client.post(ANIMATIONS, animation_body(project, asset, priority=2), format='json')
        assert anim.status_code == 201, anim.data
        resp = admin_client.post(JOBS, job_payload(asset, animation=anim.data['id'], priority=0), format='json')
        assert resp.status_code == 201, resp.data
        assert (resp.data['priority'], Job.objects.get(pk=resp.data['id']).priority) == (2, 2)


@pytest.mark.django_db
class TestPollOrder:

    def test_poll_lists_urgent_high_normal_low_each_oldest_first(self, worker_with_token, asset):
        """PR-5: priority first (highest on top), then oldest, then id."""
        _worker, client = worker_with_token
        rows = [('LowOld', 0, 1), ('NormalNew', 1, 6), ('UrgentNew', 3, 7), ('HighOld', 2, 2),
                ('NormalOld', 1, 3), ('UrgentOld', 3, 4), ('LowNew', 0, 8), ('HighNew', 2, 5)]
        for name, priority, minutes in rows:
            job = Job.objects.create(name=name, asset=asset, output_file_pattern=f'//r/{name}_####.png',
                                     priority=priority)
            Job.objects.filter(pk=job.pk).update(
                submitted_at=BASE + timedelta(minutes=minutes), queued_at=BASE + timedelta(minutes=minutes))
        resp = client.get(JOBS, POLL)
        assert resp.status_code == 200, resp.data
        assert [job['name'] for job in resp.data] == [
            'UrgentOld', 'UrgentNew', 'HighOld', 'HighNew', 'NormalOld', 'NormalNew', 'LowOld', 'LowNew']
