# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``requeue/`` after a failed image assembly (issue #642): the DONE tiles
whose image cannot be used are rendered again, the good ones are kept.
"""

import pytest
from PIL import Image

from workers import tile_images
from workers.models import Job, JobStatus, TiledJob, TiledJobStatus
from workers.services.assembly_recovery import retry_tiled_job
from workers.views import cascade_actions

from .requeue_tile_helpers import (
    DAMAGE, anim, fail_frame, fail_tiled, media_root, png, tile_path, tiled, tiles_of,
)
from .worker_write_race_helpers import JOBS_URL, claim, png_upload

__all__ = ['anim', 'media_root', 'tiled']


def _requeue(client, parent):
    kind = 'tiled-jobs' if isinstance(parent, TiledJob) else 'animations'
    return client.post(f'/api/{kind}/{parent.pk}/requeue/')


def _statuses(tiles):
    return [Job.objects.get(pk=tile.pk).status for tile in tiles]


@pytest.mark.django_db
@pytest.mark.parametrize('damage', DAMAGE.values(), ids=DAMAGE.keys())
def test_requeue_renders_only_the_unusable_tile_of_a_tiled_job_again(
    tiled, admin_client, django_capture_on_commit_callbacks, damage,
):
    """#642: every kind of unusable tile goes back to the queue; the good tiles and their files stay."""
    tiles = tiles_of(tiled)
    good_files = [tile_path(tile) for tile in (tiles[0], tiles[2], tiles[3])]
    damage(tiles[1])
    fail_tiled(tiled)

    with django_capture_on_commit_callbacks(execute=True):
        resp = _requeue(admin_client, tiled)

    assert (resp.status_code, resp.data) == (200, {'requeued': 1})
    assert _statuses(tiles) == [JobStatus.DONE, JobStatus.QUEUED, JobStatus.DONE, JobStatus.DONE]
    assert not Job.objects.get(pk=tiles[1].pk).output_file
    assert all(path.exists() for path in good_files)
    tiled.refresh_from_db()
    assert (tiled.status, tiled.error_message) == (TiledJobStatus.RENDERING, '')


@pytest.mark.django_db
def test_requeue_of_an_animation_renders_the_unusable_tiles_of_the_failed_frame(anim, admin_client):
    """#642: the same for a frame of a tiled animation; the other frame is not touched."""
    frame, other = anim.frames.order_by('frame_number')
    tiles = tiles_of(frame)
    DAMAGE['file-gone'](tiles[0])
    DAMAGE['wrong-size'](tiles[3])
    fail_frame(frame)

    resp = _requeue(admin_client, anim)

    assert (resp.status_code, resp.data) == (200, {'requeued': 2})
    assert _statuses(tiles) == [JobStatus.QUEUED, JobStatus.DONE, JobStatus.DONE, JobStatus.QUEUED]
    assert set(_statuses(tiles_of(other))) == {JobStatus.DONE}
    anim.refresh_from_db()
    assert (anim.status, anim.error_message) == (JobStatus.RENDERING, '')


@pytest.mark.django_db(transaction=True)
def test_a_failed_assembly_is_repaired_by_requeue_and_one_render(tiled, admin_client, worker_with_token):
    """#642: assembly fails, requeue, the worker renders the one tile, the image is assembled."""
    worker, worker_client = worker_with_token
    tile = tiles_of(tiled)[2]
    DAMAGE['truncated'](tile)
    fail_tiled(tiled)

    assert _requeue(admin_client, tiled).data == {'requeued': 1}
    claim(worker, worker_client, tile.pk)
    upload = worker_client.post(f'{JOBS_URL}{tile.pk}/upload_output/',
                                data={'output_file': png_upload('tile.png', (32, 32))}, format='multipart')
    done = worker_client.patch(f'{JOBS_URL}{tile.pk}/', {'status': 'DONE', 'render_time_seconds': 1},
                               format='json')

    assert (upload.status_code, done.status_code) == (200, 200), (upload.data, done.data)
    tiled.refresh_from_db()
    assert (tiled.status, tiled.error_message) == (TiledJobStatus.DONE, '')
    with Image.open(tiled.output_file.path) as image:
        assert image.size == (64, 64)


@pytest.mark.django_db
def test_a_tile_that_could_not_be_checked_is_not_requeued(tiled, admin_client, mocker):
    """#642: disk or permission trouble says nothing about the image, so the tile is kept."""
    tiles = tiles_of(tiled)
    DAMAGE['wrong-size'](tiles[0])
    fail_tiled(tiled)
    mocker.patch.object(tile_images.Image, 'open', side_effect=PermissionError(13, 'Permission denied'))

    resp = _requeue(admin_client, tiled)

    assert (resp.status_code, resp.data) == (200, {'requeued': 0})
    assert set(_statuses(tiles)) == {JobStatus.DONE}
    tiled.refresh_from_db()
    assert tiled.status == TiledJobStatus.ERROR


def _retry_runs(tiled, tile):
    """An assembly retry claims the job (its assembly has not run yet)."""
    tile_path(tile).write_bytes(png((32, 32)))
    retry_tiled_job(tiled.pk)


def _tile_changes(tiled, tile):
    """The tile has another file than the one that was judged."""
    Job.objects.filter(pk=tile.pk).update(output_file='assets/other/tile.png')


@pytest.mark.django_db
@pytest.mark.parametrize('meanwhile, status', [
    (_retry_runs, TiledJobStatus.ASSEMBLING), (_tile_changes, TiledJobStatus.ERROR),
], ids=['retry-running', 'tile-changed'])
def test_what_changed_between_the_check_and_the_lock_is_left_alone(
    tiled, admin_client, mocker, django_capture_on_commit_callbacks, meanwhile, status,
):
    """#642: the tile and its assembly are checked again under the locks."""
    tile = tiles_of(tiled)[0]
    DAMAGE['wrong-size'](tile)
    fail_tiled(tiled)
    real = cascade_actions.find_unusable_tiles

    def _judge_then_change(parent):
        found = real(parent)
        assert list(found) == [tile.pk]
        meanwhile(tiled, tile)
        return found

    mocker.patch.object(cascade_actions, 'find_unusable_tiles', side_effect=_judge_then_change)

    with django_capture_on_commit_callbacks(execute=False):
        resp = _requeue(admin_client, tiled)

    assert (resp.status_code, resp.data) == (200, {'requeued': 0})
    assert set(_statuses(tiles_of(tiled))) == {JobStatus.DONE}
    tiled.refresh_from_db()
    assert tiled.status == status


@pytest.mark.django_db
def test_a_requeue_without_a_failed_assembly_reads_no_image(tiled, admin_client, mocker):
    """#642: only a failed assembly makes a requeue look at tile images."""
    tiles = tiles_of(tiled)
    Job.objects.filter(pk=tiles[0].pk).update(status=JobStatus.ERROR, output_file='')
    TiledJob.objects.filter(pk=tiled.pk).update(status=TiledJobStatus.ERROR, error_message='1 of 4 tiles failed.')
    opened = mocker.spy(tile_images.Image, 'open')

    resp = _requeue(admin_client, tiled)

    assert (resp.status_code, resp.data) == (200, {'requeued': 1})
    opened.assert_not_called()


@pytest.mark.django_db
def test_a_failed_assembly_without_a_usable_size_requeues_nothing(tiled, admin_client):
    """#642: where the job's settings give no image size, no tile can be judged; the requeue still answers."""
    TiledJob.objects.filter(pk=tiled.pk).update(render_settings={'render.resolution_percentage': 0})
    fail_tiled(tiled)

    resp = _requeue(admin_client, tiled)

    assert (resp.status_code, resp.data) == (200, {'requeued': 0})
