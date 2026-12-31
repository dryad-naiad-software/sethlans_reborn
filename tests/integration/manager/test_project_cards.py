# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests for the render a project shows (#859): which one, its counts, its state and its picture.

The state rules are tested in ``tests/unit/manager/test_project_card_rules.py``.
"""

import pytest

from workers.constants import TilingConfiguration
from workers.models import AnimationFrame, AnimationVideo, Job, JobStatus, Project, QueueSetting, TiledJob

from .estimate_helpers import NOW, add_pieces, ago, animation, done, rendering, tiled_job, waiting

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('fixed_clock')]

PROJECTS = '/api/projects/'


def put(row, status, submitted=1000, ended=None, **fields):
    """Give a render its own state and times (seconds ago) without signals."""
    type(row).objects.filter(pk=row.pk).update(
        status=status, submitted_at=ago(submitted), completed_at=None if ended is None else ago(ended), **fields)
    return row


def single(asset, status, submitted=1000, ended=None, name='SingleImage', **fields):
    Job.objects.bulk_create([Job(asset=asset, name=name, output_file_pattern='//f_####.png')])  # no signals
    row = Job.objects.latest('pk')  # MySQL gives a bulk-created row no pk
    return put(row, status, submitted, ended, **fields)


def card(client, asset):
    """The project in the detail, whose card must be the one in the list."""
    detail = client.get(f'{PROJECTS}{asset.project_id}/').data
    listed = next(row for row in client.get(PROJECTS).data if row['id'] == detail['id'])
    for name in ('current_render', 'renders_total', 'last_activity'):
        assert listed[name] == detail[name]
    return detail


def render(client, asset):
    return card(client, asset)['current_render']


def test_a_project_without_renders(admin_client, asset):
    """#859: no render, no state; the last activity is the newest thing made in it, here its scene."""
    Project.objects.filter(pk=asset.project_id).update(created_at=ago(100))
    shown = card(admin_client, asset)
    assert (shown['current_render'], shown['renders_total']) == (None, 0)
    assert shown['last_activity'] == asset.created_at.isoformat().replace('+00:00', 'Z')


def test_every_field_of_an_animation(admin_client, asset):
    """#859: frames, the failed one counted, and the estimate of #857: 200 s left is shown as 3 minutes."""
    row = animation(asset, done(100), {'status': JobStatus.ERROR}, rendering(0), *waiting(1), name='Flight')
    put(row, 'RENDERING', thumbnail='assets/p/thumbnails/a.png')
    shown = render(admin_client, asset)
    assert shown == {
        'kind': 'animation', 'id': str(row.pk), 'name': 'Flight', 'state': 'rendering', 'done': 1, 'total': 4,
        'failed': 1, 'unit': 'frames', 'thumbnail': 'http://testserver/media/assets/p/thumbnails/a.png',
        'estimated_seconds_left': 180, 'finished_at': None,
    }


def test_a_tiled_job_and_a_single_image(admin_client, asset):
    """#859: tiles of the grid, and one image that ended; only an ended render has ``finished_at``."""
    tiles = put(tiled_job(asset, done(100), *waiting(3)), 'RENDERING')
    shown = render(admin_client, asset)
    assert (shown['kind'], shown['id'], shown['done'], shown['total'], shown['unit'], shown['finished_at']) == (
        'tiled', str(tiles.pk), 1, 4, 'tiles', None)
    tiles.delete()
    image = single(asset, 'DONE', ended=60)
    shown = render(admin_client, asset)
    assert (shown['kind'], shown['id'], shown['done'], shown['total'], shown['unit'], shown['state']) == (
        'single', str(image.pk), 1, 1, 'image', 'done')
    assert shown['finished_at'] == ago(60).isoformat().replace('+00:00', 'Z')


def test_a_tiled_animation_counts_frames(admin_client, asset):
    """#859: frames, not tiles; a frame whose tiles were only canceled is canceled, not failed."""
    row = animation(asset, tiling_config=TilingConfiguration.TILE_2X2)
    put(row, 'ERROR', ended=5, start_frame=1, end_frame=3)
    ended = {'DONE': done(10), 'CANCELED': {'status': JobStatus.CANCELED}, 'ERROR': {'status': JobStatus.ERROR}}
    for number, tile in enumerate(ended, start=1):
        frame = AnimationFrame.objects.create(
            animation=row, frame_number=number, status='DONE' if tile == 'DONE' else 'ERROR')
        add_pieces(asset, [{**piece, 'animation_frame': frame} for piece in (ended[tile], done(10))], animation=row)
    shown = render(admin_client, asset)
    assert (shown['done'], shown['total'], shown['failed'], shown['state']) == (1, 3, 1, 'failed')
    Job.objects.filter(status=JobStatus.ERROR).update(status=JobStatus.CANCELED)
    shown = render(admin_client, asset)
    assert (shown['failed'], shown['state']) == (0, 'canceled')


def test_which_render_is_shown(admin_client, asset):
    """#859: the newest that renders, else the newest open one, else the one that ended last."""
    put(animation(asset, done(10), name='EndedLast'), 'DONE', submitted=9000, ended=1)
    put(animation(asset, done(10), name='EndedFirst'), 'DONE', submitted=10, ended=5)
    assert render(admin_client, asset)['name'] == 'EndedLast'
    joined = put(tiled_job(asset, *[done(10)] * 4, name='Joined'), 'ASSEMBLING', submitted=3000)
    waits = put(animation(asset, *waiting(2), name='Waits'), 'QUEUED', submitted=2000)
    assert render(admin_client, asset)['name'] == 'Waits'
    put(joined, 'ASSEMBLING', submitted=1500)
    assert render(admin_client, asset)['name'] == 'Joined'
    single(asset, 'RENDERING', submitted=8000, name='RendersOld')
    put(animation(asset, rendering(5), name='RendersNew'), 'RENDERING', submitted=7000)
    assert render(admin_client, asset)['name'] == 'RendersNew'
    put(waits, 'QUEUED', submitted=1)
    assert render(admin_client, asset)['name'] == 'RendersNew'
    assert card(admin_client, asset)['renders_total'] == 6


def test_two_of_the_same_time_are_told_apart_by_id(admin_client, asset):
    """#859: the higher id."""
    for name in ('First', 'Second'):
        put(animation(asset, *waiting(1), name=name), 'QUEUED', submitted=50)
    assert render(admin_client, asset)['name'] == 'Second'


def test_a_paused_render_does_not_hide_one_that_renders(admin_client, asset):
    """#859: a newer animation that is half done but paused only waits."""
    single(asset, 'RENDERING', submitted=900, name='Renders')
    held = put(animation(asset, done(10), *waiting(2, is_paused=True), name='Held'), 'RENDERING', submitted=10)
    assert render(admin_client, asset)['name'] == 'Renders'
    Job.objects.filter(name='Renders').delete()
    shown = render(admin_client, asset)
    assert (shown['id'], shown['state']) == (str(held.pk), 'paused')


@pytest.mark.parametrize('level', ['project', 'queue'])
def test_a_paused_project_or_queue(admin_client, asset, level):
    """#859: the render whose last piece still runs stays first; once nothing runs the newest is paused."""
    runs = put(animation(asset, rendering(5), *waiting(1), name='Runs'), 'RENDERING', submitted=900)
    put(animation(asset, done(10), *waiting(1), name='Halfway'), 'RENDERING', submitted=10)
    if level == 'project':
        Project.objects.filter(pk=asset.project_id).update(is_paused=True)
    else:
        QueueSetting(queue_paused=True).save()
    shown = render(admin_client, asset)
    assert (shown['name'], shown['state']) == ('Runs', 'rendering')
    runs.jobs.filter(status=JobStatus.RENDERING).update(status=JobStatus.QUEUED)
    shown = render(admin_client, asset)
    assert (shown['name'], shown['state']) == ('Halfway', 'paused')


def test_a_video_being_made(admin_client, asset):
    """#859: a finished animation is open again while a video of it is made, and has not finished meanwhile."""
    row = put(animation(asset, done(10), name='Film'), 'DONE', submitted=900, ended=500)
    single(asset, 'DONE', submitted=100, ended=50)
    assert render(admin_client, asset)['kind'] == 'single'
    video = AnimationVideo.objects.create(animation=row, settings={}, status='ASSEMBLING')
    shown = render(admin_client, asset)
    assert (shown['name'], shown['state'], shown['finished_at']) == ('Film', 'assembling', None)
    AnimationVideo.objects.filter(pk=video.pk).update(status='DONE', completed_at=ago(-30))
    assert render(admin_client, asset)['kind'] == 'single'
    assert card(admin_client, asset)['last_activity'] == ago(-30).isoformat().replace('+00:00', 'Z')


def test_the_picture(admin_client, asset):
    """#859: the render's newest picture, else the project's newest, else none; a tile is no picture."""
    tiles = put(tiled_job(asset, done(10, thumbnail='tile.png'), *waiting(3), name='Tiles'), 'RENDERING', submitted=5)
    assert render(admin_client, asset)['thumbnail'] is None

    old = put(tiled_job(asset, *[done(10)] * 4, name='OldTiles'), 'DONE', 9000, 800, thumbnail='old-tiles.png')
    assert render(admin_client, asset)['thumbnail'].endswith('/media/old-tiles.png')
    single(asset, 'DONE', 9000, 700, thumbnail='single.png')
    assert render(admin_client, asset)['thumbnail'].endswith('/media/single.png')
    in_tiles = animation(asset, done(10, ended_ago=600, thumbnail='tile.png'), name='InTiles',
                         tiling_config=TilingConfiguration.TILE_2X2)
    frame = AnimationFrame.objects.create(animation=in_tiles, frame_number=1)
    in_tiles.jobs.update(animation_frame=frame)
    put(in_tiles, 'QUEUED', 9500, thumbnail='in-tiles.png')
    assert render(admin_client, asset)['thumbnail'].endswith('/media/in-tiles.png')

    # Frames whose worker sent the thumbnail along: the animation has none of its own.
    put(animation(asset, done(10, 90, thumbnail='newest.png'), done(10, 95, thumbnail='older.png'), *waiting(1),
                  name='Frames'), 'RENDERING', submitted=1)
    assert render(admin_client, asset)['thumbnail'].endswith('/media/newest.png')
    old.delete()
    assert TiledJob.objects.get() == tiles


@pytest.mark.parametrize('make, state, total', [(animation, 'done', 2), (tiled_job, 'failed', 4)],
                         ids=['animation', 'tiled-job'])
def test_a_deleted_piece_ends_its_render(admin_client, asset, make, state, total):
    """#859 with #862: an animation is done with the frames that are left, a tiled image has failed; both have an end."""
    row = put(make(asset, done(10), *waiting(1)), 'RENDERING', submitted=900)
    assert render(admin_client, asset)['state'] == 'rendering'
    assert admin_client.delete(f"/api/jobs/{row.jobs.get(status=JobStatus.QUEUED).pk}/").status_code == 204
    shown = render(admin_client, asset)
    assert (shown['id'], shown['state'], shown['done'], shown['total']) == (str(row.pk), state, 1, total)
    assert shown['finished_at'] == NOW.isoformat().replace('+00:00', 'Z')
    image = single(asset, 'DONE', submitted=100, ended=-1)  # a second after the delete
    assert render(admin_client, asset)['id'] == str(image.pk)


@pytest.mark.parametrize('make', [animation, tiled_job], ids=['animation', 'tiled-job'])
def test_an_old_render_that_lost_a_piece_and_never_ended(admin_client, asset, make):
    """#859: a row left open before #862 reads as failed, never as being joined, and hides nothing newer."""
    row = put(make(asset, done(10), *waiting(1)), 'RENDERING', submitted=900)
    row.jobs.filter(status=JobStatus.QUEUED).delete()  # not through the route, which would settle the row
    row.refresh_from_db()
    assert row.status == 'RENDERING'
    shown = render(admin_client, asset)
    assert (shown['id'], shown['state'], shown['finished_at']) == (str(row.pk), 'failed', None)
    image = single(asset, 'DONE', submitted=100, ended=50)
    assert render(admin_client, asset)['id'] == str(image.pk)


def test_the_last_frame_being_joined(admin_client, asset):
    """#859: every tile is done and one frame is joined: assembling, ahead of an image that has ended."""
    row = put(animation(asset, tiling_config=TilingConfiguration.TILE_2X2), 'RENDERING', submitted=900)
    frame = AnimationFrame.objects.create(animation=row, frame_number=1, status='ASSEMBLING')
    add_pieces(asset, [done(10, animation_frame=frame)] * 4, animation=row)
    single(asset, 'DONE', submitted=100, ended=50)
    shown = render(admin_client, asset)
    assert (shown['id'], shown['state']) == (str(row.pk), 'assembling')
