# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#551: ``POST/PUT/PATCH /api/jobs/`` refuses a frame range on a Blender job.

A standalone Blender job has one output to upload, so a range is refused (400
under ``end_frame``, pointing to ``animations/``). Animations and tiled jobs
create their own jobs without the serializer and still work.
"""
import pytest

from workers.constants_scene import FRAME_RANGE
from workers.models import Job

from .cycles_feature_set_helpers import JOBS_URL, blend_asset, job_payload, post

pytestmark = pytest.mark.django_db


@pytest.fixture
def asset(scene_roots):
    return blend_asset('4.5', 'single551')


def test_issue_551_create_with_a_range_is_refused(admin_client, asset):
    """#551: start 1, end 5 is a 400 under end_frame with the animations hint."""
    resp = post(admin_client, 'job', asset, start_frame=1, end_frame=5)
    assert (resp.status_code, resp.data) == (400, {'end_frame': [FRAME_RANGE]})
    assert 'animations/' in FRAME_RANGE
    assert not Job.objects.exists()


def test_issue_551_create_with_one_frame_works(admin_client, asset):
    """#551: a single frame still creates the job."""
    resp = post(admin_client, 'job', asset, start_frame=7, end_frame=7)
    assert resp.status_code == 201, resp.data


@pytest.mark.parametrize('method, body', [
    ('patch', {'end_frame': 4}),
    ('patch', {'start_frame': 3}),
    ('put', {'start_frame': 1, 'end_frame': 4}),
], ids=['patch end', 'patch start', 'put'])
def test_issue_551_update_making_a_range_is_refused(admin_client, asset, method, body):
    """#551: an update whose result is a range is refused and changes nothing."""
    job = Job.objects.get(pk=post(admin_client, 'job', asset).data['id'])
    if method == 'put':
        body = job_payload(asset, **body)
    resp = getattr(admin_client, method)(f'{JOBS_URL}{job.pk}/', data=body, format='json')
    assert (resp.status_code, resp.data) == (400, {'end_frame': [FRAME_RANGE]})
    job.refresh_from_db()
    assert (job.start_frame, job.end_frame) == (1, 1)


def test_issue_551_update_moving_the_single_frame_and_status_patch_work(admin_client, asset):
    """#551: both frames moved together, and a patch of other fields, are not refused."""
    job = Job.objects.get(pk=post(admin_client, 'job', asset).data['id'])
    url = f'{JOBS_URL}{job.pk}/'
    assert admin_client.patch(url, data={'start_frame': 9, 'end_frame': 9}, format='json').status_code == 200
    assert admin_client.patch(url, data={'name': 'renamed'}, format='json').status_code == 200


def test_issue_551_animations_and_tiled_jobs_still_create_their_jobs(admin_client, asset):
    """#551: the ranged animation spawns one job per frame; a tiled job spawns its tiles."""
    assert post(admin_client, 'animation', asset, start_frame=1, end_frame=3).status_code == 201
    assert post(admin_client, 'tiled_job', asset).status_code == 201
    assert all(j.start_frame == j.end_frame for j in Job.objects.all())
    assert Job.objects.count() == 3 + 4
