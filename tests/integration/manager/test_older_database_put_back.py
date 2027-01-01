# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
An older copy of the database put back over newer files (#927): the
manager's next start keeps the pictures, scenes and versions that copy does
not know, and a later start removes them once they are 30 days old.
"""
import os
import time
from unittest import mock

import pytest
from django.core.files.base import ContentFile

from workers.models import Asset, Job, ManagerSettings, Project, SequenceSubmission
from workers.services import media_sweep

from .delete_lock_helpers import sequence_rows
from .scene_helpers import scene_asset
from .unreal_helpers import unreal_asset

pytestmark = pytest.mark.django_db


def _render(asset, name):
    job = Job(name=name, asset=asset, status='DONE')
    job.output_file = ContentFile(b'picture', name='0001.png')
    job.save()
    return job.output_file.path


def _version_file(submission, media):
    path = media / 'sequences' / str(submission.project_id) / str(submission.pk) / 'shots' / '0001' / '0000001.png'
    path.parent.mkdir(parents=True)
    path.write_bytes(b'frame')
    return str(path)


def _all_31_days_old(*roots):
    stamp = time.time() - 31 * 86400
    for root in roots:
        for folder, _folders, files in os.walk(root, topdown=False):
            for name in files:
                os.utime(os.path.join(folder, name), (stamp, stamp))
            os.utime(folder, (stamp, stamp))


def test_newer_files_are_kept_for_30_days(project, default_version, scene_roots, tmp_path):
    """#927: with the rows made since the copy gone, a start keeps their files and warns once with the counts
    (folders: the newer project's pictures and scenes, one version; files: one picture, one scene); after
    30 days they go, and what the copy knows stays."""
    media = tmp_path / 'media'
    scene, unreal = scene_asset(project), unreal_asset()
    _, [old_version] = sequence_rows(unreal, [1])
    known = [scene.blend_file.path, _render(scene, 'Known'), _version_file(old_version, media)]
    # Made after the copy of the database:
    newer_scene = scene_asset(project, name='Newer')
    other = Project.objects.create(name='NewerProject', blender_version=default_version)
    other_scene = scene_asset(other)
    _, [new_version] = sequence_rows(unreal, [2])
    newer = [newer_scene.blend_file.path, _render(newer_scene, 'Newer'), other_scene.blend_file.path,
             _render(other_scene, 'Other'), _version_file(new_version, media)]
    SequenceSubmission.objects.filter(pk=new_version.pk).delete()
    Asset.objects.filter(pk__in=[newer_scene.pk, other_scene.pk]).delete()
    Project.objects.filter(pk=other.pk).delete()
    manager_id = ManagerSettings.objects.get(pk=1).manager_id
    (media / media_sweep.MARKER).write_text(str(manager_id), encoding='utf-8')

    with mock.patch.object(media_sweep, 'logger') as log:
        result = media_sweep.sweep_at_start()
    assert (result['folders'], result['files'], result['versions']) == (0, 0, 0)
    assert [path for path in (*known, *newer) if not os.path.isfile(path)] == []
    log.warning.assert_called_once_with(mock.ANY, 3, 2, 30)

    _all_31_days_old(media, scene_roots[0])
    with mock.patch.object(media_sweep, 'logger') as log:
        result = media_sweep.sweep_at_start()
    assert (result['folders'], result['files'], result['versions']) == (2, 2, 1)
    assert [path for path in newer if os.path.lexists(path)] == []
    assert all(os.path.isfile(path) for path in known)
    log.warning.assert_not_called()
