# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Scene folders on project delete and at start (Blender scenes SC-UP-10,
test 13a, AC-9a): ``SCENE_ROOT/<uuid>`` goes with its Blender project (a
link there only as a link); the start sweep removes deleted projects'
folders and unreferenced files over 30 days old (#927), only when the media
marker allows it, and always empties ``upload-tmp/``.
"""
import os
import time
import uuid

import pytest

from workers.models import Project
from workers.services import media_sweep, media_sweep_scenes, project_delete
from workers.services.media_sweep_age import SweepBudget

from .scene_helpers import scene_asset
from .scene_links import folder_link

pytestmark = pytest.mark.django_db


def _old(*paths, days=31):
    stamp = time.time() - days * 86400
    for path in paths:
        os.utime(path, (stamp, stamp))


def _file(path, data=b'x'):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_delete_removes_the_scene_folder(admin_client, project, scene_roots, django_capture_on_commit_callbacks):
    """SC-UP-10, AC-9a: after commit, ``SCENE_ROOT/<uuid>`` is gone with the project's scene in it."""
    asset = scene_asset(project)
    folder = scene_roots[0] / str(project.pk)
    assert (folder / os.path.basename(asset.blend_file.name)).is_file()
    with django_capture_on_commit_callbacks(execute=True):
        assert admin_client.delete(f'/api/projects/{project.pk}/').status_code == 204
    assert not folder.exists()


def test_a_linked_scene_folder_loses_only_the_link(project, default_version, scene_roots):
    """SC-UP-10: a link or junction in place of the folder is removed as a link; its target stays."""
    other = Project.objects.create(name='OtherProject', blender_version=default_version)
    target = scene_roots[0] / str(other.pk)
    kept = _file(target / 'keep.blend')
    folder_link(target, scene_roots[0] / str(project.pk))
    assert project_delete.remove_scene_folder(project.pk) is True
    assert not os.path.lexists(scene_roots[0] / str(project.pk))
    assert kept.is_file()


@pytest.fixture
def scene_tree(project, scene_roots):
    """A deleted project's old and young folders, and a live project's files."""
    root = scene_roots[0]
    asset = scene_asset(project)
    referenced = root.joinpath(*asset.blend_file.name.split('/'))
    gone_old, gone_young = root / str(uuid.uuid4()), root / str(uuid.uuid4())
    live = root / str(project.pk)
    tree = {
        'deleted old': _file(gone_old / 'a.blend'), 'deleted young': _file(gone_young / 'b.blend'),
        'orphan old': _file(live / 'orphan.zip'), 'orphan young': _file(live / 'young.zip'),
        'referenced old': referenced, 'other name': _file(root / 'notes' / 'x.txt'),
    }
    _old(tree['deleted old'], gone_old, tree['orphan old'], referenced, root / 'notes')
    _old(tree['orphan young'], tree['deleted young'], days=29)
    _old(gone_young)  # its own time is old, the file in it is not
    return root, tree


def test_the_sweep_removes_only_old_unreferenced_scene_entries(scene_tree):
    """SC-UP-10, #927: an old folder of no project and an old unreferenced file go; young ones (29 days) stay
    and are counted as kept; referenced and others stay."""
    root, tree = scene_tree
    budget = SweepBudget(60)
    folders, files = media_sweep_scenes.sweep_scenes(budget)
    assert (budget.kept_folders, budget.kept_files) == ({f"scenes/{tree['deleted young'].parent.name}"}, 1)
    assert (folders, files) == (1, 1)
    assert not tree['deleted old'].parent.exists() and not tree['orphan old'].exists()
    for name in ('deleted young', 'orphan young', 'referenced old', 'other name'):
        assert tree[name].exists(), name


def test_the_sweep_never_descends_into_a_link(project, scene_roots, tmp_path):
    """SC-UP-10: a link inside a live project's folder is an entry, never walked into."""
    scene_asset(project)
    outside = tmp_path / 'outside'
    victim = _file(outside / 'victim.blend')
    _old(victim)
    folder_link(outside, scene_roots[0] / str(project.pk) / 'linked')
    media_sweep_scenes.sweep_scenes(SweepBudget(60))
    assert victim.is_file()


def test_a_skipped_marker_keeps_scenes_but_empties_upload_tmp(scene_tree, scene_roots):
    """SC-UP-10: with the marker step skipping (no marker yet), the scene folder is untouched; upload-tmp is emptied."""
    _, tree = scene_tree
    upload = scene_roots[1]
    leftover = _file(upload / 'k1.upload.blend')
    _file(upload / 'nested' / 'x')
    result = media_sweep.sweep_at_start()
    assert (result['folders'], result['files']) == (0, 0)
    assert all(path.exists() for path in tree.values())
    assert upload.is_dir() and not leftover.exists() and list(upload.iterdir()) == []


def test_upload_tmp_is_created_when_missing(scene_roots):
    """SC-UP-2: the start step makes the folder."""
    assert not scene_roots[1].exists()
    assert media_sweep_scenes.empty_upload_folder() == 0
    assert scene_roots[1].is_dir()


def test_an_allowed_marker_sweeps_the_scenes_at_start(scene_tree, scene_roots, settings):
    """SC-UP-10: the scene steps run after VO-DEL-6 step 4 when the marker step allows steps 3-4."""
    from workers.models import ManagerSettings
    _, tree = scene_tree
    media = scene_roots[0].parent / 'media'
    media.mkdir()
    (media / media_sweep.MARKER).write_text(str(ManagerSettings.objects.get(pk=1).manager_id), encoding='utf-8')
    result = media_sweep.sweep_at_start()
    assert (result['folders'], result['files']) == (1, 1)
    assert not tree['deleted old'].exists() and not tree['orphan old'].exists()
    assert tree['referenced old'].exists()
