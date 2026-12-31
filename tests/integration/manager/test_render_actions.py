# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Integration tests: the ``actions`` of a render are what its own routes accept from this caller (#867)."""

import pytest

from workers.models import Animation, AnimationVideo, Job, JobStatus, TiledJob

from .accounts.helpers import make_project, make_user, sign_in
from .estimate_helpers import add_pieces, animation, done, plain_asset, rendering, tiled_job, waiting
from .render_action_helpers import checked_actions
from .requeue_tile_helpers import DAMAGE, anim, fail_frame, fail_tiled, finish_tiles, media_root, tiled, tiles_of

__all__ = ['anim', 'media_root', 'tiled']
pytestmark = pytest.mark.django_db
ERROR, CANCELED = {'status': JobStatus.ERROR}, {'status': JobStatus.CANCELED}
ALWAYS = {'delete', 'priority'}


@pytest.fixture
def ann(media_root):
    return make_user('ann')


@pytest.fixture
def scene(ann):
    return plain_asset(make_project(ann))


@pytest.mark.parametrize('piece, expected', [
    (waiting(1)[0], {'pause', 'cancel'}), (waiting(1, is_paused=True)[0], {'resume', 'cancel'}),
    (rendering(5), {'cancel'}), (done(5), set()), (ERROR, {'retry'}), (CANCELED, {'retry'}),
], ids=['waiting', 'paused', 'rendering', 'done-without-file', 'failed', 'canceled'])
def test_a_single_image(ann, scene, piece, expected):
    """#867: each state of a job of its own, asked for and tried by its owner."""
    add_pieces(scene, [piece])
    assert checked_actions(sign_in(ann), scene.project_id) == expected | ALWAYS


def test_a_finished_single_image_can_be_downloaded(ann, scene):
    """#867: with the address its picture gives."""
    finish_tiles(add_pieces(scene, [done(5)]))
    assert checked_actions(sign_in(ann), scene.project_id) == {'download'} | ALWAYS


@pytest.mark.parametrize('make', [animation, tiled_job], ids=['animation', 'tiled'])
@pytest.mark.parametrize('pieces, expected', [
    ([rendering(5), *waiting(2), *waiting(1, is_paused=True)], {'pause', 'resume', 'cancel'}),
    ([done(5), ERROR, CANCELED, rendering(5)], {'retry', 'cancel'}),
    ([rendering(5)] * 4, {'cancel'}),
], ids=['waiting-and-paused', 'failed', 'rendering'])
def test_a_render_of_several_pieces(ann, scene, make, pieces, expected):
    """#867: what at least one of its pieces allows."""
    row = make(scene, *pieces)
    finish_tiles(row.jobs.filter(status=JobStatus.DONE))
    download = {'download'} if make is animation and done(5)['status'] in [piece['status'] for piece in pieces] else set()
    assert checked_actions(sign_in(ann), scene.project_id) == expected | download | ALWAYS


@pytest.mark.parametrize('make, download', [(animation, {'download'}), (tiled_job, set())], ids=['animation', 'tiled'])
def test_a_canceled_render_of_several_pieces(ann, scene, make, download):
    """#874: once canceled it can be taken up again or deleted, and the frames so far downloaded."""
    row = make(scene, done(5), rendering(5), *waiting(2))
    finish_tiles(row.jobs.filter(status=JobStatus.DONE))
    kind = 'animations' if make is animation else 'tiled-jobs'
    assert sign_in(ann).post(f'/api/{kind}/{row.pk}/cancel/').status_code == 200
    assert checked_actions(sign_in(ann), scene.project_id) == {'retry'} | download | ALWAYS


def test_joining_can_not_be_canceled(ann, scene):
    """#874: with every tile finished nothing is left to cancel."""
    row = tiled_job(scene, *[done(5)] * 4)
    TiledJob.objects.filter(pk=row.pk).update(status='ASSEMBLING')
    assert checked_actions(sign_in(ann), scene.project_id) == ALWAYS


@pytest.mark.parametrize('priority', [1, 2], ids=['normal', 'high'])
def test_high_priority_is_for_admins(ann, admin_client, scene, priority):
    """#867: a user may not change work an admin has put first."""
    for model, make in ((Animation, animation), (TiledJob, tiled_job), (Job, lambda asset: add_pieces(asset, waiting(1))[0])):
        row = make(scene)
        model.objects.filter(pk=row.pk).update(priority=priority)
        assert ('priority' in checked_actions(sign_in(ann), scene.project_id)) == (priority == 1)
        assert 'priority' in checked_actions(admin_client, scene.project_id)
        row.delete()


def test_a_video_being_built_keeps_its_animation(ann, scene):
    """#867: no delete while the file is written."""
    row = animation(scene, done(5))
    Animation.objects.filter(pk=row.pk).update(status=JobStatus.DONE)
    finish_tiles(row.jobs.all())
    video = AnimationVideo.objects.create(animation=row, settings={'container': 'mp4'}, status='ASSEMBLING')
    assert checked_actions(sign_in(ann), scene.project_id) == {'download', 'priority'}
    AnimationVideo.objects.filter(pk=video.pk).update(status='DONE')
    assert 'delete' in checked_actions(sign_in(ann), scene.project_id)


def test_tiles_that_could_not_be_joined(admin_client, tiled):
    """#867: render the damaged ones again or join again; with a tile deleted neither can help."""
    DAMAGE['wrong-size'](tiles_of(tiled)[0])
    fail_tiled(tiled)
    assert checked_actions(admin_client, tiled.project_id) == {'retry', 'retry_assembly'} | ALWAYS
    Job.objects.filter(pk=tiles_of(tiled)[1].pk).delete()
    assert checked_actions(admin_client, tiled.project_id) == ALWAYS


def test_frames_that_could_not_be_joined(admin_client, anim):
    """#867: the same for the frames of an animation; one frame that is still whole can be repaired."""
    first, second = anim.frames.order_by('frame_number')
    for frame in (first, second):
        DAMAGE['wrong-size'](tiles_of(frame)[0])
        fail_frame(frame)
    Animation.objects.filter(pk=anim.pk).update(status=JobStatus.ERROR)
    assert checked_actions(admin_client, anim.project_id) == {'retry', 'retry_assembly'} | ALWAYS
    Job.objects.filter(pk=tiles_of(first)[1].pk).delete()
    Job.objects.filter(pk=tiles_of(second)[1].pk).update(status=JobStatus.CANCELED)
    anim.frames.filter(pk=second.pk).update(error_message='1 of 4 tiles were canceled.')
    assert checked_actions(admin_client, anim.project_id) == {'retry'} | ALWAYS
    Job.objects.filter(pk=tiles_of(second)[2].pk).delete()
    assert checked_actions(admin_client, anim.project_id) == ALWAYS


def test_only_an_admin_joins_again(ann, admin_client, tiled):
    """#867: ``retry-assembly/`` is refused for a user, so it is not offered."""
    tiled.project.owner = ann
    tiled.project.save()
    DAMAGE['wrong-size'](tiles_of(tiled)[0])
    fail_tiled(tiled)
    assert checked_actions(sign_in(ann), tiled.project_id) == {'retry'} | ALWAYS
