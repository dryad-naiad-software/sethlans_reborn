# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The files of a deleted render go once its delete commits (#929): a job, a
tiled job, an animation (frames, tiles, videos) and everything made from a
scene.  A file another row names, or one that is in use, stays.
"""
import itertools
import os
from unittest import mock

import pytest
from django.db import OperationalError, transaction

from workers.models import (
    Animation, AnimationFrame, AnimationVideo, Asset, Job, Project, SequenceSubmission, TiledJob,
)
from workers.models.upload_paths_sequence import run_sound_name
from workers.services import deleted_files

from .delete_lock_helpers import sequence_rows
from .estimate_helpers import add_pieces, animation, tiled_job
from .scene_helpers import scene_asset
from .unreal_helpers import unreal_asset, unreal_project

pytestmark = pytest.mark.django_db

_numbers = itertools.count()


@pytest.fixture
def media(scene_roots, tmp_path):
    return tmp_path / 'media'


@pytest.fixture
def scene(project, media):
    return scene_asset(project)


def _put(media, name):
    path = media.joinpath(*name.split('/'))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'picture')
    return path


def _with_files(media, project, rows, *fields, folder='outputs/render-1'):
    """Give every row of ``rows`` a file of its own in each of ``fields``; returns their paths."""
    paths = []
    for row in rows:
        for field in fields:
            where = 'thumbnails' if field == 'thumbnail' else folder
            name = f'assets/{project.pk}/{where}/{next(_numbers)}.png'
            type(row).objects.filter(pk=row.pk).update(**{field: name})
            paths.append(_put(media, name))
    return paths


def _job(scene, media):
    row = Job.objects.create(asset=scene, name='One', status='DONE')
    return f'/api/jobs/{row.pk}/', _with_files(media, scene.project, [row], 'output_file', 'thumbnail')


def _tiled(scene, media):
    row = tiled_job(scene, {'status': 'DONE'}, {'status': 'DONE'})
    return (f'/api/tiled-jobs/{row.pk}/',
            _with_files(media, scene.project, [row, *row.jobs.all()], 'output_file', 'thumbnail'))


def _animation(scene, media):
    """An animation with a frame joined from a tile, a frame job and a video."""
    row = animation(scene, {'status': 'DONE'})
    frame = AnimationFrame.objects.create(animation=row, frame_number=2, status='DONE')
    add_pieces(scene, [{'status': 'DONE', 'animation': row}], animation_frame=frame)
    video = AnimationVideo.objects.create(animation=row, settings={}, status='DONE')
    return f'/api/animations/{row.pk}/', [
        *_with_files(media, scene.project, [frame, *row.jobs.all()], 'output_file', 'thumbnail'),
        *_with_files(media, scene.project, [row], 'thumbnail'),
        *_with_files(media, scene.project, [video], 'file', folder='outputs/render-1/videos/1')]


def _scene(scene, media):
    """Everything made from the scene."""
    paths = [path for make in (_job, _tiled, _animation) for path in make(scene, media)[1]]
    return f'/api/assets/{scene.pk}/', paths


@pytest.mark.parametrize('make', [_job, _tiled, _animation, _scene])
def test_the_files_go_when_the_delete_commits(admin_client, project, scene, media, make,
                                              django_capture_on_commit_callbacks):
    """#929: nothing goes before the commit; then every file of the deleted rows and the folder they leave empty.
    The files of another render of the project stay."""
    _url, others = _job(scene_asset(project, name='Other'), media)
    others.append(_put(media, f'assets/{project.pk}/outputs/other-2/1.png'))
    url, paths = make(scene, media)
    with django_capture_on_commit_callbacks() as callbacks:
        assert admin_client.delete(url).status_code == 204
    assert all(path.is_file() for path in paths)
    others[0] = others[0].rename(others[0].parent.parent / 'moved.png')  # only the deleted files hold the folder now
    for callback in callbacks:
        callback()
    assert [path for path in paths if path.exists()] == []
    assert all(path.is_file() for path in others)
    assert not (media / 'assets' / str(project.pk) / 'outputs' / 'render-1').exists()


@pytest.mark.parametrize('make', [_job, _tiled, _animation, _scene])
def test_a_rolled_back_delete_keeps_the_files(admin_client, scene, media, make, django_capture_on_commit_callbacks):
    """#929: the files go only with a committed delete."""
    url, paths = make(scene, media)
    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        with pytest.raises(RuntimeError), transaction.atomic():
            admin_client.delete(url)
            raise RuntimeError
    assert callbacks == []
    assert all(path.is_file() for path in paths)


def test_a_piece_takes_only_its_own_files(admin_client, scene, media, django_capture_on_commit_callbacks):
    """#929: one frame of an animation goes; the other frames and the folder, where more may be written, stay."""
    row = animation(scene, {'status': 'DONE'}, {'status': 'RENDERING'})
    gone, going_on = row.jobs.order_by('pk')
    path, = _with_files(media, scene.project, [gone], 'output_file')
    with django_capture_on_commit_callbacks(execute=True):
        assert admin_client.delete(f'/api/jobs/{gone.pk}/').status_code == 204
    assert not path.exists() and path.parent.is_dir()
    assert Job.objects.filter(pk=going_on.pk).exists()


@pytest.mark.parametrize('model, field', [(Job, 'thumbnail'), (TiledJob, 'output_file'), (Animation, 'thumbnail')])
def test_a_file_another_row_names_stays(admin_client, scene, media, model, field,
                                        django_capture_on_commit_callbacks):
    """#929: a path that a living row still names is not removed, whatever kind of row it is."""
    url, (output, thumbnail) = _job(scene, media)
    other = {Job: lambda: Job.objects.create(asset=scene, name='Two'), TiledJob: lambda: tiled_job(scene),
             Animation: lambda: animation(scene)}[model]()
    model.objects.filter(pk=other.pk).update(**{field: output.relative_to(media).as_posix()})
    with django_capture_on_commit_callbacks(execute=True):
        assert admin_client.delete(url).status_code == 204
    assert output.is_file() and not thumbnail.exists()


def test_a_busy_file_stays_and_the_others_go(admin_client, scene, media, django_capture_on_commit_callbacks):
    """#929: a file in use (Windows) is logged and left to the start sweep; the delete and the rest succeed."""
    url, (output, thumbnail) = _job(scene, media)
    real = os.unlink

    def unlink(path, *args, **kwargs):
        if str(path) == str(output):
            raise PermissionError('in use')
        real(path, *args, **kwargs)

    with mock.patch('workers.services.media_remove.os.unlink', unlink), \
            mock.patch.object(deleted_files, 'logger') as log, django_capture_on_commit_callbacks(execute=True):
        assert admin_client.delete(url).status_code == 204
    assert output.is_file() and not thumbnail.exists()
    log.warning.assert_called_once_with(mock.ANY, 1, 30)


def test_a_name_outside_the_project_folders_is_left_alone(admin_client, scene, media,
                                                          django_capture_on_commit_callbacks):
    """#929: only files in project folders are removed, and no name leads out of them.  Neither counts as left
    for the start sweep, which does not take them."""
    url, (output, thumbnail) = _job(scene, media)
    other, above = _put(media, 'assets/other/1.png'), _put(media, 'assets/1.png')
    Job.objects.update(output_file='assets/other/1.png', thumbnail=f'assets/{scene.project_id}/../1.png')
    with mock.patch.object(deleted_files, 'logger') as log, django_capture_on_commit_callbacks(execute=True):
        assert admin_client.delete(url).status_code == 204
    assert all(path.is_file() for path in (output, thumbnail, other, above))
    log.warning.assert_called_once()  # the refused path


def test_a_large_delete_ends_in_a_thread(admin_client, scene, media, monkeypatch,
                                         django_capture_on_commit_callbacks):
    """#929: the request removes files only for its share of time; a thread removes the rest."""
    url, paths = _animation(scene, media)
    monkeypatch.setattr(deleted_files, '_BATCH', 2)
    monkeypatch.setattr(deleted_files, 'IN_REQUEST_SECONDS', 0)
    with mock.patch.object(deleted_files.threading, 'Thread') as thread, \
            django_capture_on_commit_callbacks(execute=True):
        assert admin_client.delete(url).status_code == 204
    thread.return_value.start.assert_called_once_with()
    assert all(path.is_file() for path in paths)
    with mock.patch.object(deleted_files, 'connections'):  # this thread's connection is the test's
        thread.call_args.kwargs['target']()
    assert [path for path in paths if path.exists()] == []


def test_a_database_error_in_the_request_leaves_all_to_the_thread(admin_client, scene, media, monkeypatch,
                                                                  django_capture_on_commit_callbacks):
    """#929: an error (a locked database) ends the removal in the request only; no batch is lost."""
    url, paths = _animation(scene, media)
    real, answers = deleted_files._still_named, iter([OperationalError('locked')])

    def asked(names):
        for error in answers:
            raise error
        return real(names)

    monkeypatch.setattr(deleted_files, '_still_named', asked)
    with mock.patch.object(deleted_files.threading, 'Thread') as thread, \
            django_capture_on_commit_callbacks(execute=True):
        assert admin_client.delete(url).status_code == 204
    assert all(path.is_file() for path in paths)
    with mock.patch.object(deleted_files, 'connections'):
        thread.call_args.kwargs['target']()
    assert [path for path in paths if path.exists()] == []


@pytest.mark.parametrize('make', [_tiled, _animation, _scene])
def test_a_scene_moved_earlier_takes_the_files_of_its_former_project(admin_client, scene, media, make, default_version,
                                                                     django_capture_on_commit_callbacks):
    """#929, #930: a scene cannot move any more, but a row moved earlier has its files in the former project's
    folder; they go too, unless a row names them."""
    url, paths = make(scene, media)
    shared = Job.objects.create(asset=scene_asset(scene.project, name='Stays'), name='Shared')
    Job.objects.filter(pk=shared.pk).update(output_file=paths[0].relative_to(media).as_posix())
    new = Project.objects.create(name='NewHome', blender_version=default_version)
    Asset.objects.filter(pk=scene.pk).update(project=new)
    with django_capture_on_commit_callbacks(execute=True):
        assert admin_client.delete(url).status_code == 204
    assert [path for path in paths if path.exists()] == paths[:1]


def test_a_sound_job_takes_its_sound_file(admin_client, media, django_capture_on_commit_callbacks):
    """#929: the sound of a deleted sound job goes; the version's other files stay."""
    asset = unreal_asset()
    _, [version] = sequence_rows(asset, [1])
    job = Job.objects.create(asset=asset, name='Sound', status='DONE', renderer='UNREAL', unreal_kind='audio',
                             sequence_submission=version)
    name = run_sound_name(asset.project_id, version.pk, job.pk)
    Job.objects.filter(pk=job.pk).update(output_file=name)
    sound, frame = _put(media, name), _put(media, f'sequences/{asset.project_id}/{version.pk}/shots/0001/0000001.png')
    with django_capture_on_commit_callbacks(execute=True):
        assert admin_client.delete(f'/api/jobs/{job.pk}/').status_code == 204
    assert not sound.exists() and frame.is_file()


def test_an_unreal_scene_takes_its_versions_folders(admin_client, media, django_capture_on_commit_callbacks):
    """#929: the folders of the scene's versions go; another scene's version stays."""
    gone, kept = unreal_asset(), unreal_asset(unreal_project('KeptProj'), name='Kept')
    frames = []
    for asset, versions in ((gone, [1, 2]), (kept, [1])):
        for row in sequence_rows(asset, versions)[1]:
            frames.append(_put(media, f'sequences/{asset.project_id}/{row.pk}/shots/0001/0000001.png'))
    with django_capture_on_commit_callbacks(execute=True):
        assert admin_client.delete(f'/api/assets/{gone.pk}/').status_code == 204
    assert SequenceSubmission.objects.count() == 1
    assert [path.is_file() for path in frames] == [False, False, True]
    assert not frames[0].parents[2].exists()


def test_every_model_with_stored_files_is_asked():
    """#929: a new file field under the project's folders must be asked too before a file is removed."""
    from django.apps import apps
    stored = {model for model in apps.get_models() if deleted_files._file_fields(model)}
    assert stored == {*deleted_files.MODELS, Asset}  # a scene lies in its own folder
