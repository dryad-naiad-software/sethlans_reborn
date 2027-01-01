# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#911: a short database error while the manager starts must not leave what a
stopped manager was building "building" until the next start.
"""

from unittest import mock

import pytest

from tests._database_errors import failing_statements
from workers import animation_video_startup, video_queue, video_retry, video_startup
from workers.models import Animation, AnimationVideo, ManagerSettings, SequenceShot, TiledJob
from workers.services.assembly_recovery import reset_interrupted_image_assemblies

from ..unreal_helpers import unreal_asset
from .build_helpers import finish_pieces, version
from .submission_helpers import VIDEO, ffmpeg_ready

pytestmark = pytest.mark.django_db(transaction=True)  # a failed statement must not end the test's transaction


@pytest.fixture
def pauses(monkeypatch):
    seen = []
    monkeypatch.setattr(video_retry.time, 'sleep', seen.append)
    return seen


@pytest.fixture
def submission(admin_client, worker_with_token, settings, tmp_path):
    """A version whose first shot video waits, marked as being built by a stopped manager."""
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    ManagerSettings.objects.get_or_create(pk=1, defaults={'manager_id': 'm', 'enrollment_key': 'k'})
    worker, client = worker_with_token
    row = version(admin_client, unreal_asset(), worker, client, video_settings=VIDEO, sound=False)
    finish_pieces(client, worker, row)
    SequenceShot.objects.filter(submission=row, index=1).update(video_status='ASSEMBLING', assembly_boot='old-boot')
    video_queue.stop_for_tests()
    yield row
    video_queue.stop_for_tests()


def test_an_animation_video_is_still_reset(project, asset, pauses):
    animation = Animation.objects.create(
        name='Cut', project=project, asset=asset, output_file_pattern='f_####.png',
        start_frame=1, end_frame=2, frame_step=1, status='DONE')
    video = AnimationVideo.objects.create(animation=animation, status='ASSEMBLING', settings={})

    with failing_statements(r'^UPDATE .workers_animationvideo', times=3) as hit:
        assert animation_video_startup.reset_interrupted_assemblies() == 1

    video.refresh_from_db()
    assert (video.status, len(hit), pauses) == ('ERROR', 3, [1, 3, 6])


@pytest.mark.parametrize('statement', ['SELECT', 'UPDATE'])
def test_every_tiled_image_is_still_reset(project, asset, pauses, statement):
    """Whether the rows could not be read, or one of them could not be written."""
    for name in ('One', 'Two'):
        TiledJob.objects.create(name=name, project=project, asset=asset, status='ASSEMBLING',
                                final_resolution_x=64, final_resolution_y=64, tile_count_x=2, tile_count_y=2)

    with failing_statements(rf'^{statement} .*workers_tiledjob', times=1) as hit:
        assert reset_interrupted_image_assemblies() == 2

    assert (len(hit), pauses) == (1, [1])
    assert set(TiledJob.objects.values_list('status', flat=True)) == {'ERROR'}


@pytest.mark.parametrize('pattern', [
    r'^UPDATE .workers_sequenceshot. SET .video_status',  # marking it as waiting again
    r'^SELECT DISTINCT .workers_sequencesubmission',      # finding what waits
    r'^UPDATE .workers_sequencesubmission. SET (?!.\w+_status)',  # queuing one version
], ids=['reset', 'find', 'queue'])
def test_a_sequence_video_is_still_queued(submission, pauses, pattern):
    with mock.patch.object(video_queue, 'start', side_effect=video_queue.start_manual_for_tests), ffmpeg_ready(), \
            failing_statements(pattern, times=1) as hit:
        video_startup.on_server_start()

    assert (len(hit), pauses) == (1, [1])
    assert SequenceShot.objects.get(submission=submission, index=1).video_status == 'PENDING'
    assert (submission.pk, 1, 'video') in video_queue._queued
