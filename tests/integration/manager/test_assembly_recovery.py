# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Image assembly left unfinished (issue #225): the server start fails rows
stuck ``ASSEMBLING``, and ``retry-assembly/`` (admin only) runs them again.
"""

import io

import pytest
from django.core.files.base import ContentFile
from django.db import OperationalError, transaction
from PIL import Image

from workers import animation_video_startup
from workers.models import (
    Animation, AnimationFrame, AnimationFrameStatus, Job, JobStatus, TiledJob, TiledJobStatus,
)
from workers.services.assembly_recovery import reset_interrupted_image_assemblies, run_assembly


@pytest.fixture
def media_root(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


def _png(size):
    buf = io.BytesIO()
    Image.new('RGBA', size, 'red').save(buf, format='PNG')
    return ContentFile(buf.getvalue(), name='tile.png')


def _finish_tiles(jobs):
    """Each 64x64 2x2 tile DONE with a real 32x32 output, without signals."""
    for job in jobs:
        job.output_file.save('tile.png', _png((32, 32)), save=False)
        Job.objects.filter(pk=job.pk).update(status=JobStatus.DONE, output_file=job.output_file.name)


@pytest.fixture
def tiled_job(media_root, admin_client, project, asset):
    resp = admin_client.post('/api/tiled-jobs/', {
        'name': 'RetryTiled', 'project': str(project.pk), 'asset_id': asset.pk,
        'final_resolution_x': 64, 'final_resolution_y': 64, 'tile_count_x': 2, 'tile_count_y': 2,
    }, format='json')
    assert resp.status_code == 201, resp.data
    job = TiledJob.objects.get(pk=resp.data['id'])
    _finish_tiles(job.jobs.all())
    TiledJob.objects.filter(pk=job.pk).update(status=TiledJobStatus.ASSEMBLING)
    return job


@pytest.fixture
def animation(media_root, admin_client, project, asset):
    resp = admin_client.post('/api/animations/', {
        'name': 'RetryAnim', 'project': str(project.pk), 'asset_id': asset.pk, 'start_frame': 1, 'end_frame': 1,
        'output_file_pattern': '//render/####.png', 'tiling_config': '2x2',
        'render_settings': {'render.resolution_x': 64, 'render.resolution_y': 64},
    }, format='json')
    assert resp.status_code == 201, resp.data
    anim = Animation.objects.get(pk=resp.data['id'])
    _finish_tiles(anim.jobs.all())
    AnimationFrame.objects.filter(animation=anim).update(status=AnimationFrameStatus.ASSEMBLING)
    Animation.objects.filter(pk=anim.pk).update(status=JobStatus.RENDERING)
    return anim


@pytest.mark.django_db
def test_server_start_fails_tiled_jobs_and_frames_left_assembling(tiled_job, animation, monkeypatch):
    """#225: a crash between commit and on_commit leaves ASSEMBLING; the start hook fails both."""
    monkeypatch.setattr(animation_video_startup, '_done', False)

    assert animation_video_startup.reset_for_server() is True

    tiled_job.refresh_from_db()
    animation.refresh_from_db()
    frame = animation.frames.get()
    assert tiled_job.status == TiledJobStatus.ERROR
    assert tiled_job.error_message.startswith('Tile assembly failed: ')
    assert frame.error_message.startswith('Frame assembly failed: ')
    assert animation.status == JobStatus.ERROR
    assert reset_interrupted_image_assemblies() == 0


@pytest.mark.django_db
def test_retry_assembles_a_failed_tiled_job(tiled_job, admin_client, django_capture_on_commit_callbacks):
    """#225: every tile is DONE, so requeue has nothing to do; the retry action assembles."""
    reset_interrupted_image_assemblies()

    with django_capture_on_commit_callbacks(execute=True):
        resp = admin_client.post(f'/api/tiled-jobs/{tiled_job.pk}/retry-assembly/')

    assert (resp.status_code, resp.data) == (200, {'retrying': 1})
    tiled_job.refresh_from_db()
    assert (tiled_job.status, tiled_job.error_message) == (TiledJobStatus.DONE, '')
    assert Image.open(tiled_job.output_file.path).size == (64, 64)
    again = admin_client.post(f'/api/tiled-jobs/{tiled_job.pk}/retry-assembly/')
    assert again.status_code == 409


@pytest.mark.django_db
def test_retry_assembles_a_failed_animation_frame(animation, admin_client, django_capture_on_commit_callbacks):
    """#225: the retry action on an animation assembles its failed frames and finishes it."""
    reset_interrupted_image_assemblies()

    with django_capture_on_commit_callbacks(execute=True):
        resp = admin_client.post(f'/api/animations/{animation.pk}/retry-assembly/')

    assert (resp.status_code, resp.data) == (200, {'retrying': 1})
    animation.refresh_from_db()
    assert animation.status == JobStatus.DONE
    assert animation.frames.get().status == AnimationFrameStatus.DONE


@pytest.mark.django_db
def test_retry_is_refused_when_a_tile_is_gone(tiled_job, admin_client):
    """#225: without every tile file the retry could only fail again."""
    reset_interrupted_image_assemblies()
    Job.objects.filter(pk=tiled_job.jobs.first().pk).update(output_file='')

    resp = admin_client.post(f'/api/tiled-jobs/{tiled_job.pk}/retry-assembly/')

    assert resp.status_code == 409, resp.data
    assert TiledJob.objects.get(pk=tiled_job.pk).status == TiledJobStatus.ERROR


@pytest.mark.django_db
def test_an_error_inside_the_assembly_callback_fails_the_row(tiled_job):
    """#225: an error the assembler does not catch must not leave ASSEMBLING."""
    def _boom(pk):
        raise RuntimeError('database went away')

    with pytest.raises(RuntimeError):
        run_assembly(_boom, TiledJob, tiled_job.pk)

    tiled_job.refresh_from_db()
    assert tiled_job.status == TiledJobStatus.ERROR
    assert tiled_job.error_message == 'Tile assembly failed: Unexpected error (RuntimeError); see the manager log.'


@pytest.mark.django_db
def test_assembly_result_is_dropped_when_the_row_left_assembling(tiled_job, mocker):
    """#225 (L6): the DONE save only applies to a row still ASSEMBLING."""
    from workers import image_assembler

    real = image_assembler._stitch_tiles

    def _stitch_then_fail_row(*args):
        result = real(*args)
        TiledJob.objects.filter(pk=tiled_job.pk).update(status=TiledJobStatus.ERROR, error_message='other')
        return result

    mocker.patch.object(image_assembler, '_stitch_tiles', side_effect=_stitch_then_fail_row)

    image_assembler.assemble_tiled_job_image(tiled_job.pk)

    tiled_job.refresh_from_db()
    assert (tiled_job.status, tiled_job.error_message) == (TiledJobStatus.ERROR, 'other')
    assert not tiled_job.output_file
    assert tiled_job.jobs.exclude(output_file='').count() == 4


@pytest.mark.django_db
def test_retry_is_refused_for_a_done_job_and_for_a_tile_failure(tiled_job, admin_client):
    """#225: only a failed assembly is retried."""
    url = f'/api/tiled-jobs/{tiled_job.pk}/retry-assembly/'
    for status, message in ((TiledJobStatus.DONE, ''), (TiledJobStatus.ERROR, '1 of 4 tiles did not complete.')):
        TiledJob.objects.filter(pk=tiled_job.pk).update(status=status, error_message=message)

        resp = admin_client.post(url)

        assert resp.status_code == 409, resp.data
        assert TiledJob.objects.get(pk=tiled_job.pk).status == status


@pytest.mark.django_db
def test_a_second_retry_before_the_assembly_ran_is_refused(
    tiled_job, admin_client, django_capture_on_commit_callbacks,
):
    """#225: the first retry claimed the row, so a second one cannot start another run."""
    reset_interrupted_image_assemblies()
    url = f'/api/tiled-jobs/{tiled_job.pk}/retry-assembly/'

    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        first = admin_client.post(url)
        second = admin_client.post(url)

    assert (first.status_code, second.status_code) == (200, 409)
    assert len([c for c in callbacks if 'assembly' in c.__qualname__ or '_claim_again' in c.__qualname__]) == 1


@pytest.mark.django_db
def test_one_locked_row_does_not_stop_the_startup_reset(tiled_job, animation, mocker):
    """#225: each interrupted row is failed on its own."""
    from workers.services import assembly_recovery

    real = assembly_recovery.fail_assembly

    def _locked_first(model, pk, error):
        if model is TiledJob:
            raise OperationalError('database is locked')
        return real(model, pk, error)

    mocker.patch.object(assembly_recovery, 'fail_assembly', side_effect=_locked_first)
    mocker.patch('workers.video_retry.wait')

    assert reset_interrupted_image_assemblies() == 1
    assert animation.frames.get().status == AnimationFrameStatus.ERROR


@pytest.mark.django_db
def test_a_retried_write_inside_a_transaction_is_refused(tiled_job):
    """#225: a retry inside an outer transaction could not redo what was rolled back."""
    from workers.services.assembly_recovery import fail_assembly

    with transaction.atomic(), pytest.raises(RuntimeError, match='durable'):
        fail_assembly(TiledJob, tiled_job.pk, 'x')


@pytest.mark.django_db
def test_the_reason_names_no_path_the_log_does_and_the_job_can_be_retried(
    tiled_job, admin_client, mocker, django_capture_on_commit_callbacks,
):
    """UR-OW-7, #225: a failed write stores only the OS reason; the manager's log keeps the path."""
    from workers import image_assembler

    path = r'\\nas-box\share\Users\jdoe\final.png'
    failing = mocker.patch.object(image_assembler, '_stitch_tiles',
                                  side_effect=PermissionError(13, 'Permission denied', path))
    critical = mocker.spy(image_assembler.logger, 'critical')

    image_assembler.assemble_tiled_job_image(tiled_job.pk)

    tiled_job.refresh_from_db()
    assert tiled_job.error_message == 'Tile assembly failed: Permission denied'
    assert 'jdoe' in critical.call_args.args[0] and critical.call_args.kwargs['exc_info'] is True

    mocker.stop(failing)
    with django_capture_on_commit_callbacks(execute=True):
        resp = admin_client.post(f'/api/tiled-jobs/{tiled_job.pk}/retry-assembly/')

    assert resp.status_code == 200, resp.data
    assert TiledJob.objects.get(pk=tiled_job.pk).status == TiledJobStatus.DONE


@pytest.mark.django_db
@pytest.mark.parametrize('content, reason', [
    pytest.param(None, 'The image of tile 0, 0 is missing.', id='missing'),
    pytest.param(b'not an image', 'The image of tile 0, 0 could not be read.', id='unreadable'),
])
def test_a_bad_tile_file_gives_a_name_free_reason(tiled_job, content, reason):
    """UR-OW-7: Pillow's and the OS's texts quote the tile's full path; the stored reason does not."""
    from pathlib import Path

    from workers import image_assembler

    tile = Path(tiled_job.jobs.order_by('name').first().output_file.path)
    if content is None:
        tile.unlink()
    else:
        tile.write_bytes(content)

    image_assembler.assemble_tiled_job_image(tiled_job.pk)

    tiled_job.refresh_from_db()
    assert tiled_job.error_message == f'Tile assembly failed: {reason}'
