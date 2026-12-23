# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Issue #642: ``retry-assembly/`` with a tile file gone, and a deleted tile
row, which no requeue or retry can repair.
"""

import pytest

from workers.models import AnimationFrame, AnimationFrameStatus, Job, JobStatus, TiledJob, TiledJobStatus
from workers.parent_dispatch import dispatch_tiled_job

from .requeue_tile_helpers import DAMAGE, anim, fail_frame, fail_tiled, media_root, tiled, tiles_of

__all__ = ['anim', 'media_root', 'tiled']

JOB_DELETED = 'A tile of this job was deleted; create the job again.'
ANIMATION_DELETED = 'A tile of this animation was deleted; create the animation again.'


@pytest.mark.django_db
def test_retry_is_refused_when_a_tile_file_is_gone(tiled, admin_client):
    """#642: a tile is only there if its file is, so the advice to requeue comes instead of a second failure."""
    DAMAGE['file-gone'](tiles_of(tiled)[0])
    fail_tiled(tiled)

    resp = admin_client.post(f'/api/tiled-jobs/{tiled.pk}/retry-assembly/')

    assert (resp.status_code, resp.data) == (
        409, {'error': 'A tile image is missing; requeue the job to render it again.'})


@pytest.mark.django_db
def test_retry_of_an_animation_runs_only_the_frames_with_all_files(
    anim, admin_client, django_capture_on_commit_callbacks,
):
    """#642: a frame with a tile file gone is left in ERROR; with none ready the answer advises a requeue."""
    first, second = anim.frames.order_by('frame_number')
    fail_frame_with_gone_tile(first)
    url = f'/api/animations/{anim.pk}/retry-assembly/'

    alone = admin_client.post(url)

    assert (alone.status_code, alone.data) == (
        409, {'error': 'A tile image is missing; requeue the animation to render it again.'})

    DAMAGE['wrong-size'](tiles_of(second)[0])
    fail_frame(second)
    with django_capture_on_commit_callbacks(execute=False):
        resp = admin_client.post(url)

    assert resp.data == {'retrying': 1}
    first.refresh_from_db()
    second.refresh_from_db()
    assert (first.status, second.status) == (AnimationFrameStatus.ERROR, AnimationFrameStatus.ASSEMBLING)


def fail_frame_with_gone_tile(frame):
    DAMAGE['file-gone'](tiles_of(frame)[0])
    return fail_frame(frame)


@pytest.mark.django_db
def test_a_deleted_tile_of_a_tiled_job_is_refused_and_the_job_stays_failed(tiled, admin_client):
    """#642: nothing changes, both actions say so, and a refresh keeps the job in ERROR."""
    tiles = tiles_of(tiled)
    DAMAGE['wrong-size'](tiles[0])
    reason = fail_tiled(tiled).error_message
    Job.objects.filter(pk=tiles[1].pk).delete()

    answers = [admin_client.post(f'/api/tiled-jobs/{tiled.pk}/{action}/') for action in ('requeue', 'retry-assembly')]
    dispatch_tiled_job(tiled.pk)

    assert [(a.status_code, a.data) for a in answers] == [(409, {'error': JOB_DELETED})] * 2
    assert {job.status for job in tiles_of(tiled)} == {JobStatus.DONE}
    tiled.refresh_from_db()
    assert (tiled.status, tiled.error_message) == (TiledJobStatus.ERROR, reason)


@pytest.mark.django_db
def test_a_deleted_tile_of_the_only_failed_frame_is_refused(anim, admin_client):
    """#642: nothing else to requeue, so 409, and the frame keeps its reason."""
    frame = anim.frames.order_by('frame_number').first()
    reason = fail_frame_with_gone_tile(frame).error_message
    Job.objects.filter(pk=tiles_of(frame)[1].pk).delete()

    answers = [admin_client.post(f'/api/animations/{anim.pk}/{action}/') for action in ('requeue', 'retry-assembly')]

    assert [(a.status_code, a.data) for a in answers] == [(409, {'error': ANIMATION_DELETED})] * 2
    frame.refresh_from_db()
    assert (frame.status, frame.error_message) == (AnimationFrameStatus.ERROR, reason)


@pytest.mark.django_db
def test_a_frame_with_a_deleted_tile_is_left_while_the_rest_is_requeued(anim, admin_client):
    """#642: the other frame is repaired; the broken frame's tiles and reason stay."""
    broken, other = anim.frames.order_by('frame_number')
    reason = fail_frame_with_gone_tile(broken).error_message
    fail_frame_with_gone_tile(other)
    broken_tiles = tiles_of(broken)
    Job.objects.filter(pk=broken_tiles[1].pk).delete()

    resp = admin_client.post(f'/api/animations/{anim.pk}/requeue/')

    assert (resp.status_code, resp.data) == (200, {'requeued': 1})
    assert [job.status for job in tiles_of(broken)] == [JobStatus.DONE] * 3
    assert tiles_of(other)[0].status == JobStatus.QUEUED
    broken.refresh_from_db()
    assert (broken.status, broken.error_message) == (AnimationFrameStatus.ERROR, reason)


@pytest.mark.django_db
def test_a_deleted_tile_of_finished_work_does_not_refuse_a_requeue(tiled, anim, admin_client):
    """#642: a finished image no longer needs its tiles, so nothing has to be created again."""
    TiledJob.objects.filter(pk=tiled.pk).update(status=TiledJobStatus.DONE)
    AnimationFrame.objects.filter(animation=anim).update(status=AnimationFrameStatus.DONE)
    Job.objects.filter(pk__in=[tiles_of(tiled)[0].pk, tiles_of(anim.frames.first())[0].pk]).delete()

    answers = [admin_client.post(f'/api/{url}/requeue/') for url in (f'tiled-jobs/{tiled.pk}', f'animations/{anim.pk}')]

    assert [(a.status_code, a.data) for a in answers] == [(200, {'requeued': 0})] * 2
