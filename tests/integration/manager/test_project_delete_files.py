# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: ``DELETE /api/projects/<id>/`` with the project's media
folders (video-output VO-DEL-2, VO-DEL-5; spec chunk 5 tests 21 and 22).

Real view, service, models and ``media_remove`` against a temporary
``MEDIA_ROOT``; on-commit callbacks are captured, so "after commit" is the
moment they run.  The lock order is ``test_delete_lock_order.py``'s and the
removal rule's edge cases (links, junctions) are the unit tests'.
"""

from pathlib import Path

import pytest
from django.db import transaction

from workers.constants_video import VideoStatus
from workers.models import (
    AnimationFrame, AnimationFrameStatus, Job, JobStatus, Project, SequenceShot, SequenceSubmission, TiledJob,
    TiledJobStatus,
)
from workers.views.projects import ProjectViewSet

from .animation_video_helpers import make_animation, make_video
from .delete_lock_helpers import project_vanishes, sequence_rows
from .unreal_helpers import unreal_asset

STILL_RENDERING = "A render of this project is still running; cancel its jobs first."
STILL_BUILDING = "A file of this project is still being built; try again when it is done."

pytestmark = pytest.mark.django_db


class Undo(Exception):
    """Rolls the test's own transaction around the delete back."""


@pytest.fixture
def media(settings, tmp_path):
    root = tmp_path / 'media'
    settings.MEDIA_ROOT = str(root)
    settings.SCENE_ROOT = tmp_path / 'scenes'  # Blender scenes SC-UP-3: scene files live here
    return root


@pytest.fixture
def asset(media, asset):
    """The conftest asset, saved under this test's ``MEDIA_ROOT`` (``media`` must come first)."""
    return asset


def _fill(media, project):
    """A file in the project's ``assets/<uuid>/`` and ``sequences/<uuid>/``; returns both folders."""
    folders = [media / 'assets' / str(project.pk), media / 'sequences' / str(project.pk)]
    for folder in folders:
        (folder / 'outputs').mkdir(parents=True, exist_ok=True)
        (folder / 'outputs' / 'frame_0001.png').write_bytes(b'png')
    return folders


def _url(project):
    return f'/api/projects/{project.pk}/'


class TestDeleteRemovesFolders:

    def test_folders_go_after_commit_and_nothing_else(self, admin_client, media, project, asset, default_version,
                                                      django_capture_on_commit_callbacks):
        """VO-DEL-2 step 4, VO-DEL-5: only ``assets/<uuid>`` and ``sequences/<uuid>`` go, and only on commit.

        A sibling project's folders, the project's old 8-character folder
        and files elsewhere under ``MEDIA_ROOT`` stay.
        """
        folders = _fill(media, project)
        scene_folder = media.parent / 'scenes' / str(project.pk)
        assert Path(asset.blend_file.path).parent == scene_folder  # SC-UP-3: the scene is in SCENE_ROOT/<uuid>
        sibling = Project.objects.create(name='SiblingProject', blender_version=default_version)
        kept = [*_fill(media, sibling), media / 'assets' / str(project.pk)[:8] / 'old.blend',
                media / 'frames' / '1.png', media / 'assets' / 'loose.txt']
        for path in kept[2:]:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'keep')

        with django_capture_on_commit_callbacks() as callbacks:
            response = admin_client.delete(_url(project))
        assert response.status_code == 204
        assert not Project.objects.filter(pk=project.pk).exists()
        assert all(folder.is_dir() for folder in folders)  # not before commit
        for callback in callbacks:
            callback()

        assert not any(folder.exists() for folder in folders)
        assert not scene_folder.exists()  # SC-UP-10, test 13a
        assert all(path.exists() for path in kept)
        assert (kept[0] / 'outputs' / 'frame_0001.png').is_file()

    def test_rollback_keeps_folders(self, admin_client, media, project, asset, django_capture_on_commit_callbacks):
        """VO-DEL-2: a delete whose transaction rolls back removes no folder."""
        folders = _fill(media, project)
        with django_capture_on_commit_callbacks(execute=True) as callbacks:
            with pytest.raises(Undo), transaction.atomic():
                assert admin_client.delete(_url(project)).status_code == 204
                raise Undo
        assert callbacks == []
        assert Project.objects.filter(pk=project.pk).exists()
        assert all((folder / 'outputs' / 'frame_0001.png').is_file() for folder in folders)

    def test_project_gone_answers_404_and_removes_nothing(self, admin_client, media, project, asset, monkeypatch,
                                                          django_capture_on_commit_callbacks):
        """VO-DEL-2: a Blender project deleted after ``get_object`` is a 404 that schedules no removal."""
        folders = _fill(media, project)
        project_vanishes(monkeypatch, ProjectViewSet)
        with django_capture_on_commit_callbacks(execute=True) as callbacks:
            response = admin_client.delete(_url(project))
        assert response.status_code == 404
        assert callbacks == []
        assert all(folder.is_dir() for folder in folders)


def _rendering_job(project, asset):
    Job.objects.create(name='BusyJob', asset=asset, output_file_pattern='//r/b.png', status=JobStatus.RENDERING)
    return project, STILL_RENDERING


def _video_assembling(project, asset):
    make_video(make_animation(project, asset), VideoStatus.ASSEMBLING)
    return project, STILL_BUILDING


def _frame_assembling(project, asset):
    AnimationFrame.objects.create(animation=make_animation(project, asset, status='RENDERING'), frame_number=1,
                                  status=AnimationFrameStatus.ASSEMBLING)
    return project, STILL_BUILDING


def _tiled_assembling(project, asset):
    TiledJob.objects.create(project=project, asset=asset, name='BusyTiles', final_resolution_x=640,
                            final_resolution_y=480, status=TiledJobStatus.ASSEMBLING)
    return project, STILL_BUILDING


def _submission_assembling(_project, _asset):
    (_discovery,), (submission,) = sequence_rows(unreal_asset(), (1,))
    SequenceSubmission.objects.filter(pk=submission.pk).update(video_status=VideoStatus.ASSEMBLING)
    return submission.project, STILL_BUILDING


def _shot_assembling(_project, _asset):
    (_discovery,), (submission,) = sequence_rows(unreal_asset(), (1,))
    SequenceShot.objects.create(submission=submission, index=1, name='Shot1', start_frame=0, end_frame=24,
                                sound_status=VideoStatus.ASSEMBLING)
    return submission.project, STILL_BUILDING


@pytest.mark.parametrize('busy', [
    _rendering_job, _video_assembling, _frame_assembling, _tiled_assembling, _submission_assembling, _shot_assembling,
], ids=['job-rendering', 'video-assembling', 'frame-assembling', 'tiled-assembling', 'submission-assembling',
        'shot-assembling'])
def test_busy_project_is_refused_and_kept(admin_client, media, project, asset, busy,
                                          django_capture_on_commit_callbacks):
    """VO-DEL-2 step 2: 409 with the exact ``error`` text; the row and both folders stay."""
    busy_project, message = busy(project, asset)
    folders = _fill(media, busy_project)
    with django_capture_on_commit_callbacks(execute=True):
        response = admin_client.delete(_url(busy_project))
    assert response.status_code == 409
    assert response.json() == {'error': message}
    assert Project.objects.filter(pk=busy_project.pk).exists()
    assert all((folder / 'outputs' / 'frame_0001.png').is_file() for folder in folders)
