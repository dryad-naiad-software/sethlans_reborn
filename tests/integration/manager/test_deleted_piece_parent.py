# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Issue #862: ``DELETE /api/jobs/<id>/`` of one tile or frame gives the parent
the state its remaining pieces give; a cascade delete does not run that code.
"""

from unittest.mock import patch

import pytest

from workers.models import (
    Animation, AnimationFrameStatus, AnimationVideo, Job, JobStatus, TiledJob, TiledJobStatus,
)
from workers.services import deleted_piece

from .delete_lock_helpers import delete_captured
from .requeue_tile_helpers import anim, fail_tiled, media_root, tiled, tiles_of

__all__ = ['anim', 'media_root', 'tiled']

TILE_REASON = 'Tile assembly failed: A tile of this job was deleted; create the job again.'
FRAME_REASON = 'Frame assembly failed: A tile of this animation was deleted; create the animation again.'
EMPTY_REASON = 'Every frame of this animation was deleted; create the animation again.'


def _delete(client, job):
    assert client.delete(f'/api/jobs/{job.pk}/').status_code == 204
    assert not Job.objects.filter(pk=job.pk).exists()


def _set(job, status, message=''):
    """Save the job as a worker's report would: the parent refresh runs."""
    job.refresh_from_db()
    job.status, job.error_message = status, message
    job.save(update_fields=['status', 'error_message'])


def _state(row):
    row.refresh_from_db()
    return row.status, row.error_message


@pytest.fixture
def tiled_waiting(tiled):
    """Three finished tiles and one waiting; the tiled job is RENDERING."""
    TiledJob.objects.filter(pk=tiled.pk).update(status=TiledJobStatus.RENDERING)
    Job.objects.filter(pk=tiles_of(tiled)[0].pk).update(status=JobStatus.QUEUED)
    return tiled


@pytest.fixture
def frames(project, asset):
    """A RENDERING three-frame animation with a waiting video; frame 1 is DONE."""
    animation = Animation.objects.create(
        project=project, asset=asset, name='Frames', output_file_pattern='//r/f_####.png', start_frame=1, end_frame=3)
    AnimationVideo.objects.create(animation=animation, settings={'preset': 'web_h264'})
    jobs = [
        Job.objects.create(name=f'Frames_F{n}', asset=asset, animation=animation, start_frame=n, end_frame=n,
                           output_file_pattern='//r/f_####.png')
        for n in (1, 2, 3)
    ]
    _set(jobs[0], JobStatus.DONE)
    return animation, jobs


@pytest.mark.django_db
class TestTiles:

    def test_waiting_tile_beside_finished_ones(self, tiled_waiting, admin_client):
        """#862: the case of the issue; the job ends with a reason and both repairs say the same."""
        _delete(admin_client, tiles_of(tiled_waiting)[0])

        assert _state(tiled_waiting) == (TiledJobStatus.ERROR, TILE_REASON)
        assert tiled_waiting.completed_at is not None
        assert admin_client.post(f'/api/tiled-jobs/{tiled_waiting.pk}/requeue/').status_code == 409

    @pytest.mark.parametrize('last', [JobStatus.DONE, JobStatus.ERROR])
    def test_goes_on_while_another_tile_is_open(self, tiled_waiting, admin_client, last):
        """#862: a rendering tile keeps the job active; its end, good or bad, settles it."""
        waiting, rendering = tiles_of(tiled_waiting)[:2]
        Job.objects.filter(pk=rendering.pk).update(status=JobStatus.RENDERING)

        _delete(admin_client, waiting)
        assert _state(tiled_waiting) == (TiledJobStatus.RENDERING, '')

        _set(rendering, last, 'Out of memory' if last == JobStatus.ERROR else '')
        assert _state(tiled_waiting) == (TiledJobStatus.ERROR, TILE_REASON)

    def test_tile_of_a_finished_image_changes_nothing(self, tiled, admin_client):
        """#862: a finished image no longer needs its tiles."""
        TiledJob.objects.filter(pk=tiled.pk).update(status=TiledJobStatus.DONE)

        _delete(admin_client, tiles_of(tiled)[0])

        assert _state(tiled) == (TiledJobStatus.DONE, '')

    def test_a_failed_assembly_keeps_its_reason(self, tiled, admin_client):
        """#862 with #642: the reason of the assembly that failed first stays."""
        tiles_of(tiled)[0].output_file.delete()
        reason = fail_tiled(tiled).error_message

        _delete(admin_client, tiles_of(tiled)[1])

        assert _state(tiled) == (TiledJobStatus.ERROR, reason)

    def test_tile_of_a_frame_fails_the_frame_then_the_animation(self, anim, admin_client):
        """#862: the frame ends with the reason; the animation follows its frames."""
        first, second = anim.frames.order_by('frame_number')
        waiting = tiles_of(first)[0]
        Job.objects.filter(pk=waiting.pk).update(status=JobStatus.QUEUED)

        _delete(admin_client, waiting)
        assert _state(first) == (AnimationFrameStatus.ERROR, FRAME_REASON)
        assert _state(anim) == (JobStatus.RENDERING, '')

        second.status = AnimationFrameStatus.DONE
        second.save(update_fields=['status'])
        assert _state(anim) == (
            JobStatus.ERROR,
            f'1 of 2 frames did not complete (1 failed). First failure: Frame 1: {FRAME_REASON}')


@pytest.mark.django_db
class TestFrames:

    def test_all_that_is_left_is_done(self, frames, admin_client):
        """#862: DONE, and the video of the animation is claimed as usual."""
        animation, (_first, second, third) = frames
        _set(second, JobStatus.DONE)

        with patch('workers.video_assembler.schedule_build') as build:
            _delete(admin_client, third)

        assert _state(animation) == (JobStatus.DONE, '')
        video = animation.videos.get()
        assert video.status == 'ASSEMBLING'
        build.assert_called_once_with(video.pk)

    def test_goes_on_or_fails_with_what_is_left(self, frames, admin_client):
        """#862: a waiting frame keeps it active, a failed one fails it, and deleting that one completes it."""
        animation, (_first, second, third) = frames
        _set(second, JobStatus.ERROR, 'Out of memory')
        assert _state(animation)[0] == JobStatus.RENDERING

        _delete(admin_client, third)
        assert _state(animation) == (
            JobStatus.ERROR, '1 of 2 frames did not complete (1 failed). First failure: Frame 2: Out of memory')

        with patch('workers.video_assembler.schedule_build'):
            _delete(admin_client, second)
        assert _state(animation) == (JobStatus.DONE, '')

    def test_no_frame_left_is_an_error(self, frames, admin_client):
        """#862: an animation with nothing in it is not DONE, and its video is not built."""
        animation, (first, second, third) = frames
        for job in (first, second, third):
            _delete(admin_client, job)

        assert _state(animation) == (JobStatus.ERROR, EMPTY_REASON)
        assert animation.videos.get().status == 'PENDING'

    def test_a_finished_animation_stays_finished_without_its_frames(self, frames, admin_client):
        """#862: its end was reached before the frames were deleted."""
        animation, jobs = frames
        with patch('workers.video_assembler.schedule_build'):
            for job in jobs[1:]:
                _set(job, JobStatus.DONE)
            animation.videos.update(status='DONE')  # while it is built no frame can go (#929)
            for job in jobs:
                _delete(admin_client, job)

        assert _state(animation) == (JobStatus.DONE, '')


@pytest.mark.django_db
class TestLocksAndCascades:

    def test_job_row_then_parent_row(self, tiled_waiting, admin_client):
        """#862, #929: a write first (SQLite), Job lock, the parent's lock, the delete, then the tiles are counted."""
        status, sqls = delete_captured(admin_client, f'/api/jobs/{tiles_of(tiled_waiting)[0].pk}/')

        def index(*texts):
            return next(i for i, sql in enumerate(sqls) if all(text in sql for text in texts))

        assert status == 204
        steps = [
            index('UPDATE "workers_job"', '__write_lock__'),
            index('FROM "workers_job"', 'FOR UPDATE'),
            index('UPDATE "workers_tiledjob"', '__write_lock__'),
            index('FROM "workers_tiledjob"', 'FOR UPDATE'),
            index('DELETE FROM "workers_job"'),
            index('COUNT(', 'FROM "workers_job"'),
        ]
        assert steps == sorted(steps), sqls

    @pytest.mark.parametrize('target', ['parent', 'asset', 'project'])
    def test_a_cascade_refreshes_no_parent(self, tiled_waiting, frames, admin_client, target):
        """#862: deleting the parent, the asset or the project removes all and brings nothing back."""
        animation, _jobs = frames
        urls = {
            'parent': [f'/api/tiled-jobs/{tiled_waiting.pk}/', f'/api/animations/{animation.pk}/'],
            'asset': [f'/api/assets/{animation.asset_id}/'],
            'project': [f'/api/projects/{animation.project_id}/'],
        }[target]

        with patch.object(deleted_piece, 'dispatch_parents') as refresh:
            assert [admin_client.delete(url).status_code for url in urls] == [204] * len(urls)

        refresh.assert_not_called()
        assert not (Job.objects.exists() or TiledJob.objects.exists() or Animation.objects.exists())
