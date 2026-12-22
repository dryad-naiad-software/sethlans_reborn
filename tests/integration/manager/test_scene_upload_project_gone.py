# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A project deleted while its scene upload is being read (review C23-3): the
upload is refused with 400 instead of a 500, and the stored file (and the
project folder the store made again) is removed at once.

A real transaction (``transaction=True``): the foreign key fails at the
insert's commit, as on a running manager.
"""
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from workers.models import Asset, Project
from workers.services.scene_limit import PROJECT_GONE
from workers.services.scene_info import runner, upload

from .scene_helpers import ASSETS_URL, STUB_BLEND, files_under

pytestmark = pytest.mark.django_db(transaction=True)


def test_a_project_deleted_during_the_read_gives_400_and_no_file(csrf_client, project, scene_roots, monkeypatch):
    """C23-3: 400 under ``project``, no row, nothing left under SCENE_ROOT or upload-tmp/."""
    def read_while_deleted(*args):
        Project.objects.filter(pk=project.pk).delete()
        return runner.ReadResult({'scene_name': 'Scene'})
    monkeypatch.setattr(upload, 'read_scene', read_while_deleted)

    resp = csrf_client.post(ASSETS_URL, {
        'name': 'Orphan', 'project': str(project.pk),
        'blend_file': SimpleUploadedFile('scene.blend', STUB_BLEND, content_type='application/octet-stream'),
    }, format='multipart')

    assert (resp.status_code, resp.data) == (400, {'project': [PROJECT_GONE]})
    assert not Asset.objects.filter(name='Orphan').exists()
    assert files_under(scene_roots[0]) == []
    assert not (scene_roots[0] / str(project.pk)).exists()
    assert files_under(scene_roots[1]) == []
