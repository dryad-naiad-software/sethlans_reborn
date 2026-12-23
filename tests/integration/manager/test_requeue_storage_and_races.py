# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Issue #642: what a requeue or retry must not take for a bad or deleted tile:
an unreachable media folder or file, a tiled job deleted meanwhile, a
renamed tile.
"""

import os

import pytest

from workers.models import AnimationFrameStatus, Job, JobStatus, TiledJob, TiledJobStatus
from workers.services import tile_check
from workers.views import cascade_actions

from .requeue_tile_helpers import (
    DAMAGE, anim, fail_frame, fail_tiled, media_root, tile_path, tiled, tiles_of,
)

__all__ = ['anim', 'media_root', 'tiled']

AWAY = "The manager's media folder cannot be reached, so the tile images cannot be checked; try again later."


@pytest.mark.django_db
@pytest.mark.parametrize('kind', ['tiled-job', 'animation'])
def test_an_unreachable_media_folder_loses_no_tile(
    request, media_root, admin_client, django_capture_on_commit_callbacks, kind,
):
    """#642: every file looks gone, so both actions are refused; with the folder back the retry finishes."""
    if kind == 'tiled-job':
        parent = assembled = request.getfixturevalue('tiled')
        url, fail, done = f'/api/tiled-jobs/{parent.pk}', fail_tiled, TiledJobStatus.DONE
    else:
        parent = request.getfixturevalue('anim')
        assembled = parent.frames.order_by('frame_number').first()
        url, fail, done = f'/api/animations/{parent.pk}', fail_frame, AnimationFrameStatus.DONE
    before = [(job.status, job.output_file.name) for job in tiles_of(assembled)]
    os.rename(media_root / 'assets', media_root / 'away')
    fail(assembled)

    answers = [admin_client.post(f'{url}/{action}/') for action in ('requeue', 'retry-assembly')]

    assert [(a.status_code, a.data) for a in answers] == [(409, {'error': AWAY})] * 2
    assert [(job.status, job.output_file.name) for job in tiles_of(assembled)] == before
    assert {status for status, _name in before} == {JobStatus.DONE}

    os.rename(media_root / 'away', media_root / 'assets')
    with django_capture_on_commit_callbacks(execute=True):
        assert admin_client.post(f'{url}/retry-assembly/').status_code == 200
    assembled.refresh_from_db()
    assert assembled.status == done and assembled.output_file


@pytest.mark.django_db
def test_a_tile_file_that_could_not_be_looked_for_is_not_gone(tiled, mocker):
    """#642: in doubt means not gone: only a file certainly missing refuses a retry."""
    unsure, gone = tiles_of(tiled)[:2]
    unsure_path, real = str(tile_path(unsure)), os.stat
    DAMAGE['file-gone'](gone)

    def _stat(path, *args, **kwargs):
        if str(path) == unsure_path:
            raise PermissionError(13, 'Permission denied')
        return real(path, *args, **kwargs)

    mocker.patch.object(tile_check.os, 'stat', side_effect=_stat)

    assert [pk for pk, _name in tile_check.find_gone_tiles(TiledJob, tiled.pk)] == [gone.pk]


@pytest.mark.django_db
def test_a_tiled_job_deleted_while_its_images_are_read_requeues_nothing(tiled, admin_client, mocker):
    """#642: the job is gone by the time of the lock; the answer is 200 with 0, not a server error."""
    DAMAGE['wrong-size'](tiles_of(tiled)[0])
    fail_tiled(tiled)
    real = cascade_actions.find_unusable_tiles

    def _read_then_delete(parent):
        found = real(parent)
        TiledJob.objects.get(pk=parent.pk).delete()
        return found

    mocker.patch.object(cascade_actions, 'find_unusable_tiles', side_effect=_read_then_delete)

    resp = admin_client.post(f'/api/tiled-jobs/{tiled.pk}/requeue/')

    assert (resp.status_code, resp.data) == (200, {'requeued': 0})


@pytest.mark.django_db
def test_a_renamed_tile_is_not_a_deleted_one(tiled, anim, admin_client):
    """#642: a tile renamed outside the API (which refuses it, #644): the failed tile beside it is still requeued."""
    frame = anim.frames.order_by('frame_number').first()
    for tiles in (tiles_of(tiled), tiles_of(frame)):
        Job.objects.filter(pk=tiles[0].pk).update(name=f'Renamed{tiles[0].pk}')
        Job.objects.filter(pk=tiles[1].pk).update(status=JobStatus.ERROR)

    answers = [admin_client.post(f'/api/{url}/requeue/') for url in (f'tiled-jobs/{tiled.pk}', f'animations/{anim.pk}')]

    assert [(a.status_code, a.data) for a in answers] == [(200, {'requeued': 1})] * 2
