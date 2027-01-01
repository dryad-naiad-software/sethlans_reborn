# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker poll's ``scene_guard`` follows the scene's uploader and the project's owner (UR-SC-4).

These scenes were all uploaded by an admin: true for a project of a person and for one with no owner; false for one
of an admin. The uploader's part is in ``accounts/test_scene_uploader_guard.py``. Both facts are read with the
poll's own query, so more jobs add no queries.
"""
import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from workers.models import Job, Project

from .accounts.helpers import make_user

pytestmark = pytest.mark.django_db

POLL = {'status': 'QUEUED', 'assigned_worker__isnull': 'true', 'available_versions': '4.2.19'}


def _job(asset, name):
    return Job.objects.create(name=name, asset=asset, output_file_pattern=f'//render/{name}_####.png')


def _poll(client):
    resp = client.get('/api/jobs/', POLL)
    assert resp.status_code == 200, resp.data
    return {row['name']: row['scene_guard'] for row in resp.data}


def _asset_of(asset, owner, name):
    project = Project.objects.create(name=name, blender_version=asset.project.blender_version, owner=owner)
    return type(asset).objects.create(project=project, name=name, blend_file=asset.blend_file.name,
                                      uploaded_by_admin=True)


def test_the_poll_says_who_is_guarded(worker_with_token, asset, admin_user):
    """UR-SC-4: person's and ownerless projects are guarded, an admin's is not."""
    _, client = worker_with_token
    person = make_user('ann')
    _job(_asset_of(asset, person, 'PersonProj'), 'ByPerson')
    _job(_asset_of(asset, admin_user, 'AdminProj'), 'ByAdmin')
    _job(asset, 'ByNobody')
    assert _poll(client) == {'ByPerson': True, 'ByAdmin': False, 'ByNobody': True}


def test_more_jobs_and_owners_add_no_queries(worker_with_token, asset, admin_user):
    """UR-SC-4: the owner (and its worker-profile check) come with the poll's query, no N+1."""
    _, client = worker_with_token
    owners = [make_user(f'user{i}') for i in range(4)]
    _job(_asset_of(asset, owners[0], 'P0'), 'J0')
    _poll(client)  # warm caches (content types, version lookups)
    with CaptureQueriesContext(connection) as one:
        _poll(client)
    for i, owner in enumerate(owners[1:] + [admin_user], start=1):
        _job(_asset_of(asset, owner, f'P{i}'), f'J{i}')
    with CaptureQueriesContext(connection) as many:
        guards = _poll(client)
    assert len(guards) == 5
    assert len(many) == len(one)
