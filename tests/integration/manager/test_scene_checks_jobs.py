# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Jobs from people the scene checks apply to (UR-SC-3).

No role exists on this branch, so the tests turn ``scene_checks_apply`` on for the admin client and check
what a Job, TiledJob and Animation then refuse. The real rule (admins are not checked) is in
``tests/unit/manager/test_scene_checks.py``; here an unchecked admin still creates every job, and a poll
answer carries ``scene_guard`` (false: nothing owns a project yet).
"""
import pytest

from workers.scene_checks import NOT_READ

from .cycles_feature_set_helpers import KINDS, blend_asset, post
from .scene_helpers import scene_asset

pytestmark = pytest.mark.django_db

ALL_KINDS = list(KINDS)


def _info(*outside):
    return {'outside_files': [{'path': path, 'kind': 'image', 'reason': 'r'} for path in outside],
            'outside_unchecked': 0}


@pytest.fixture
def project(scene_roots):
    return blend_asset('4.5', 'Seed').project


@pytest.fixture
def checked(monkeypatch):
    """The scene checks apply to every request."""
    monkeypatch.setattr('workers.serializers.job_renderer.scene_checks_apply', lambda request: True)


@pytest.mark.parametrize('kind', ALL_KINDS)
@pytest.mark.parametrize('columns', [
    {'status': 'failed', 'info': None}, {'status': '', 'info': None},
], ids=['read failed', 'not read'])
def test_a_scene_that_is_not_ready_refuses_the_job(admin_client, project, checked, kind, columns):
    """UR-SC-3: 400 under ``asset_id`` while the read is not ``ready`` (or has no file list)."""
    resp = post(admin_client, kind, scene_asset(project, **columns))
    assert (resp.status_code, resp.data) == (400, {'asset_id': [NOT_READ]})


@pytest.mark.parametrize('kind', ALL_KINDS)
def test_a_scene_that_names_an_outside_file_refuses_the_job(admin_client, project, checked, kind):
    """UR-SC-3: the path is named in the 400 of a job, tiled job and animation."""
    resp = post(admin_client, kind, scene_asset(project, info=_info('C:\\art\\tex.png')))
    assert resp.status_code == 400 and list(resp.data) == ['asset_id'], resp.data
    assert 'C:\\art\\tex.png' in resp.data['asset_id'][0]


@pytest.mark.parametrize('kind', ALL_KINDS)
def test_a_scene_the_read_could_not_check_completely_refuses_the_job(admin_client, project, checked, kind):
    """UR-SC-3: ``outside_unchecked`` above 0 refuses, and a scene read before the count existed does too."""
    unchecked = scene_asset(project, info={'outside_files': [], 'outside_unchecked': 3})
    assert post(admin_client, kind, unchecked).status_code == 400
    old = scene_asset(project, 'Old', info={'outside_files': []})
    assert post(admin_client, kind, old).status_code == 400


@pytest.mark.parametrize('kind', ALL_KINDS)
def test_a_ready_scene_with_no_outside_file_is_accepted(admin_client, project, checked, kind):
    """UR-SC-3: packed files are not listed, so a scene with only inside files passes."""
    assert post(admin_client, kind, scene_asset(project, info=_info())).status_code == 201


@pytest.mark.parametrize('kind', ALL_KINDS)
def test_an_unchecked_admin_is_not_refused(admin_client, project, kind):
    """UR-SC-3: with the real rule an admin's job is made whatever the scene names."""
    assert post(admin_client, kind, scene_asset(project, info=_info('C:\\art\\tex.png'))).status_code == 201


def test_a_job_carries_scene_guard_false(admin_client, project):
    """UR-SC-4: the job's answer (the poll and claim payload) says the worker's guard is off for now."""
    resp = post(admin_client, 'job', scene_asset(project, info=_info()))
    assert resp.status_code == 201 and resp.data['scene_guard'] is False
