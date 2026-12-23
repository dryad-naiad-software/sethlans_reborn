# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Issue #644: assembly takes a tile's place from its job name, so a tile job
cannot be renamed, and tiles that do not fill the grid exactly once are never
put together into an image with a hole.
"""

import pytest

from workers.models import AnimationFrameStatus, Job, TiledJobStatus
from workers.tile_images import MISPLACED_TILES

from .requeue_tile_helpers import anim, fail_frame, fail_tiled, media_root, tile_path, tiled, tiles_of
from .worker_write_race_helpers import JOBS_URL

__all__ = ['anim', 'media_root', 'tiled']

REFUSAL = 'The name of a tile job cannot be changed.'


@pytest.mark.django_db
@pytest.mark.parametrize('kind', ['tiled-job', 'frame'])
def test_a_tile_job_cannot_be_renamed(request, admin_client, kind):
    """#644: another name is 400 under ``name``; the job's own name sent back is accepted."""
    if kind == 'tiled-job':
        tile = tiles_of(request.getfixturevalue('tiled'))[0]
    else:
        tile = tiles_of(request.getfixturevalue('anim').frames.first())[0]
    url = f'{JOBS_URL}{tile.pk}/'

    refused = admin_client.patch(url, {'name': 'Renamed'}, format='json')
    same = admin_client.patch(url, {'name': tile.name}, format='json')

    assert (refused.status_code, refused.data) == (400, {'name': [REFUSAL]})
    assert same.status_code == 200, same.data
    assert Job.objects.get(pk=tile.pk).name == tile.name


@pytest.mark.django_db
def test_a_job_that_is_no_tile_can_still_be_renamed(admin_client, asset):
    """#644: only tile jobs keep their names."""
    job = Job.objects.create(name='Ordinary', asset=asset, output_file_pattern='//render/####.png')

    resp = admin_client.patch(f'{JOBS_URL}{job.pk}/', {'name': 'Renamed'}, format='json')

    assert resp.status_code == 200, resp.data
    assert Job.objects.get(pk=job.pk).name == 'Renamed'


def _no_place(tiles):
    Job.objects.filter(pk=tiles[1].pk).update(name='Renamed')


def _place_twice(tiles):
    Job.objects.filter(pk=tiles[1].pk).update(name=f'Other{tiles[0].name}')  # job names are unique per asset


def _misplaced(request, kind, misplace):
    """The assembled object (tiled job or frame) with one tile renamed in the database, and its parts."""
    parent = request.getfixturevalue('tiled' if kind == 'tiled-job' else 'anim')
    assembled = parent if kind == 'tiled-job' else parent.frames.order_by('frame_number').first()
    tiles = tiles_of(assembled)
    misplace(tiles)
    return parent, assembled, [tile_path(tile) for tile in tiles]


@pytest.mark.django_db
@pytest.mark.parametrize('kind', ['tiled-job', 'frame'])
def test_two_tiles_for_one_place_fail_the_assembly_and_are_kept(request, kind):
    """#644: ERROR with a reason that names no job; no image, and every tile file stays."""
    _parent, assembled, files = _misplaced(request, kind, _place_twice)

    (fail_tiled if kind == 'tiled-job' else fail_frame)(assembled)

    what = 'Tile' if kind == 'tiled-job' else 'Frame'
    assert assembled.error_message == f'{what} assembly failed: {MISPLACED_TILES}'
    assert not assembled.output_file
    assert all(path.exists() for path in files)


@pytest.mark.django_db
@pytest.mark.parametrize('kind', ['tiled-job', 'frame'])
def test_requeue_and_retry_leave_misplaced_tiles_failed(
    request, admin_client, django_capture_on_commit_callbacks, kind,
):
    """#644: a requeue renders nothing again, a retry fails once with the same reason; nothing is lost."""
    parent, assembled, files = _misplaced(request, kind, _no_place)
    reason = (fail_tiled if kind == 'tiled-job' else fail_frame)(assembled).error_message
    url = f"/api/{'tiled-jobs' if kind == 'tiled-job' else 'animations'}/{parent.pk}"

    requeued = admin_client.post(f'{url}/requeue/')
    with django_capture_on_commit_callbacks(execute=True):
        retried = admin_client.post(f'{url}/retry-assembly/')

    assert (requeued.data, retried.data) == ({'requeued': 0}, {'retrying': 1})
    assembled.refresh_from_db()
    failed = TiledJobStatus.ERROR if kind == 'tiled-job' else AnimationFrameStatus.ERROR
    assert (assembled.status, assembled.error_message) == (failed, reason)
    assert all(path.exists() for path in files)
