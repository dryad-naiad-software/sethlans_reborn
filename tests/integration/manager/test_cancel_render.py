# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Integration tests for the cancel of an animation and a tiled image (#874)."""

import pytest

from workers.models import (
    Animation, AnimationFrame, AnimationVideo, Job, JobFailure, JobStatus, TiledJob,
)
from workers.parent_dispatch import dispatch_animation, dispatch_for_job, dispatch_parents

from .estimate_helpers import NOW, add_pieces, animation, done, rendering, tiled_job, waiting
from .file_answers import close_file_answer
from .render_action_helpers import listed
from .requeue_tile_helpers import anim, finish_tiles, media_root
from .test_project_cards import PROJECTS, put

__all__ = ['anim', 'media_root']
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('fixed_clock', 'media_root')]
KINDS = {animation: 'animations', tiled_job: 'tiled-jobs'}
BOTH = pytest.mark.parametrize('make', [animation, tiled_job], ids=['animation', 'tiled'])


def act(client, row, action='cancel'):
    kind = 'animations' if isinstance(row, Animation) else 'tiled-jobs'
    return client.post(f'/api/{kind}/{row.pk}/{action}/')


def state(row):
    row.refresh_from_db()
    return row.status


def report_done(job):
    """Save the job as a worker's report would: the parent refresh runs."""
    job.refresh_from_db()
    job.status, job.render_time_seconds = JobStatus.DONE, 7
    job.save(update_fields=['status', 'render_time_seconds'])


@pytest.fixture
def no_builds(mocker):
    return mocker.patch('workers.video_assembler.schedule_build')


@BOTH
def test_what_is_open_ends_and_what_is_finished_stays(admin_client, asset, worker_with_token, make):
    """#874: waiting, paused and running pieces are canceled at the manager's time; done and failed ones are untouched."""
    row = make(asset, done(5, output_file='f.png', render_time_seconds=5), rendering(5, assigned_worker=worker_with_token[0]),
               *waiting(1), *waiting(1, is_paused=True))
    failed, = add_pieces(asset, [{'status': JobStatus.ERROR, 'error_message': 'No camera.'}],
                         **{'animation' if make is animation else 'tiled_job': row})
    put(row, 'RENDERING')
    answer = act(admin_client, row)
    assert (answer.status_code, answer.data) == (200, {'canceled': 3})
    assert (state(row), row.completed_at, row.error_message) == (JobStatus.CANCELED, NOW, '')
    finished, *ended, _failed = row.jobs.order_by('pk')
    assert (finished.status, finished.output_file.name) == (JobStatus.DONE, 'f.png')
    assert {(job.status, job.completed_at, job.assigned_worker_id, job.is_paused) for job in ended} == {
        (JobStatus.CANCELED, NOW, None, False)}
    failed.refresh_from_db()
    assert (failed.status, failed.error_message) == (JobStatus.ERROR, 'No camera.')


def test_the_frames_so_far_and_no_video(admin_client, asset, no_builds):
    """#874: they can be downloaded; the video that was asked for is not made and not announced."""
    row = put(animation(asset, done(5), done(5), *waiting(2)), 'RENDERING')
    finish_tiles(row.jobs.filter(status=JobStatus.DONE))
    video = AnimationVideo.objects.create(animation=row, settings={}, status='PENDING')
    assert listed(admin_client, asset.project_id)['videos'] == 'building'
    assert act(admin_client, row).status_code == 200
    download = admin_client.get(f'/api/animations/{row.pk}/download/')
    assert download.status_code == 200
    close_file_answer(download)
    card = admin_client.get(f'{PROJECTS}{asset.project_id}/').data['current_render']
    assert (card['state'], card['done'], card['total'], card['finished_at']) == ('canceled', 2, 4, '2026-01-02T12:00:00Z')
    shown = listed(admin_client, asset.project_id)
    assert (shown['state'], shown['videos'], shown['reason']) == ('canceled', 'none', None)
    dispatch_animation(row.pk)
    video.refresh_from_db()
    assert video.status == 'PENDING'
    no_builds.assert_not_called()


@BOTH
@pytest.mark.parametrize('status, reason', [
    ('DONE', 'This render has already finished.'), ('ERROR', 'This render has already finished.'),
    ('CANCELED', 'This render is already canceled.'),
    ('RENDERING', 'Nothing of this render waits or renders any more; its last pictures are being put together.'),
])
def test_nothing_left_to_cancel(admin_client, asset, make, status, reason):
    """#874: 409 with a plain reason, and nothing changes."""
    row = put(make(asset, *[done(5)] * 4), status, ended=50)
    before = type(row).objects.filter(pk=row.pk).values().get()
    answer = act(admin_client, row)
    assert (answer.status_code, answer.data) == (409, {'error': reason})
    assert type(row).objects.filter(pk=row.pk).values().get() == before


@BOTH
def test_try_again_goes_on_where_it_stopped(admin_client, asset, worker_with_token, make, no_builds, mocker):
    """#874: only the canceled pieces wait again, paused ones too, unpaused; the end is the usual one."""
    joined = mocker.patch('workers.image_assembler.assemble_tiled_job_image')
    row = put(make(asset, done(5), *waiting(2, is_paused=True), *waiting(1)), 'RENDERING')
    finished = row.jobs.order_by('pk').first()
    if make is animation:
        video = AnimationVideo.objects.create(animation=row, settings={}, status='PENDING')
    act(admin_client, row)
    assert act(admin_client, row, 'requeue').data == {'requeued': 3}
    assert (state(row), row.completed_at) == (JobStatus.RENDERING, None)
    again = row.jobs.exclude(pk=finished.pk)
    assert set(again.values_list('status', 'is_paused')) == {(JobStatus.QUEUED, False)}
    finished.refresh_from_db()
    assert finished.status == JobStatus.DONE
    for job in again:
        report_done(job)
    if make is animation:
        assert state(row) == JobStatus.DONE
        no_builds.assert_called_once_with(video.pk)
    else:
        assert state(row) == 'ASSEMBLING'
        assert TiledJob.objects.get(pk=row.pk).jobs.filter(status=JobStatus.DONE).count() == 4
        joined.assert_not_called()  # on commit


def test_one_piece_tried_again_takes_the_render_up(admin_client, asset):
    """#874: "Try again" of a single frame opens the animation as well; the other frames stay canceled."""
    row = put(animation(asset, done(5), *waiting(2)), 'RENDERING')
    act(admin_client, row)
    assert admin_client.post(f'/api/jobs/{row.jobs.order_by("pk").last().pk}/requeue/').status_code == 200
    assert state(row) == JobStatus.RENDERING
    assert sorted(row.jobs.values_list('status', flat=True)) == ['CANCELED', 'DONE', 'QUEUED']


def test_an_animation_in_tiles(admin_client, anim, django_capture_on_commit_callbacks):
    """#874: a frame that is being joined is finished and kept, the others end; a requeue renders only their open tiles."""
    first, second = anim.frames.order_by('frame_number')
    AnimationFrame.objects.filter(pk=first.pk).update(status='PENDING')
    with django_capture_on_commit_callbacks() as joining:
        dispatch_for_job(first.tile_jobs.first())  # its last tile is in: claimed, not joined yet
    lost = second.tile_jobs.order_by('pk').first()
    Job.objects.filter(pk=lost.pk).update(status=JobStatus.QUEUED, output_file='')
    assert act(admin_client, anim).data == {'canceled': 1}
    assert [frame.status for frame in anim.frames.order_by('frame_number')] == ['ASSEMBLING', 'ERROR']
    dispatch_animation(anim.pk)
    assert state(anim) == JobStatus.CANCELED  # a frame in the making does not open it
    for callback in joining:
        callback()
    first.refresh_from_db()
    assert (first.status, bool(first.output_file), state(anim)) == ('DONE', True, JobStatus.CANCELED)

    assert act(admin_client, anim, 'requeue').data == {'requeued': 1}
    second.refresh_from_db()
    assert (second.status, second.error_message, state(anim)) == ('PENDING', '', JobStatus.RENDERING)
    finish_tiles([lost])
    with django_capture_on_commit_callbacks(execute=True):
        dispatch_parents([(None, anim.pk, second.pk)])
    assert state(anim) == JobStatus.DONE


def test_a_failure_history_is_kept_until_the_requeue(admin_client, asset, worker_with_token):
    """#874: canceling clears nothing; taking the render up again starts afresh, as after every requeue."""
    row = put(animation(asset, *waiting(2)), 'RENDERING')
    worker = worker_with_token[0]
    JobFailure.objects.create(job=row.jobs.first(), worker=worker, worker_name=worker.name, kind='machine', error='x')
    act(admin_client, row)
    assert JobFailure.objects.count() == 1
    act(admin_client, row, 'requeue')
    assert JobFailure.objects.count() == 0
