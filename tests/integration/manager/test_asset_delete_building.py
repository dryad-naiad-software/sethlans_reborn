# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#899: a scene is not deleted while an image, video or sound file made from it is being
built: 409 with the reason, as for an animation, and nothing is lost.

The locks are in ``test_delete_lock_order.py``.
"""

from unittest import mock

import pytest

from workers.models import (
    Animation, AnimationFrame, AnimationVideo, Asset, Job, SequenceShot, SequenceSubmission, TiledJob,
)
from workers.services.asset_delete import STILL_BUILDING

from .animation_video_helpers import NTSC, assemble, created, done_frames, make_animation, make_video, video_of
from .delete_lock_helpers import sequence_rows
from .unreal_helpers import unreal_asset

pytestmark = pytest.mark.django_db
REFUSED = (409, {'error': STILL_BUILDING})


def _delete(client, asset):
    response = client.delete(f'/api/assets/{asset.pk}/')
    return response.status_code, response.data


def test_899_a_scene_deleted_during_a_build_is_refused_and_the_video_is_kept(
        admin_client, project, asset, settings, tmp_path):
    """The delete comes while FFmpeg runs; before the fix it went through and the build was thrown away."""
    settings.MEDIA_ROOT = str(tmp_path)
    animation = created(admin_client, project, asset, video=NTSC)
    done_frames(animation, tmp_path, (1, 2, 3))
    answers = []

    def run(cmd, _subject):
        with open(cmd[-1], 'wb') as handle:
            handle.write(b'fake video')
        answers.append(_delete(admin_client, asset))
        return True, None

    with mock.patch('workers.video_assembler.run_ffmpeg', run):
        video = assemble(video_of(animation))
    assert answers == [REFUSED]
    assert video.status == 'DONE' and (tmp_path / video.file.name).exists()
    assert Job.objects.filter(asset=asset).count() == 3
    assert _delete(admin_client, asset) == (204, None)
    assert not Animation.objects.exists() and not AnimationVideo.objects.exists() and not Job.objects.exists()


@pytest.mark.parametrize('item', ['video_status', 'sound_status', 'sound_video_status'])
@pytest.mark.parametrize('of_a_shot', [True, False], ids=['shot', 'whole'])
def test_899_an_unreal_project_is_refused_while_a_file_of_a_version_is_built(admin_client, item, of_a_shot):
    asset = unreal_asset()
    _discoveries, [submission] = sequence_rows(asset, (1,))
    shot = SequenceShot.objects.create(submission=submission, index=1, name='s1', start_frame=0, end_frame=4)
    row = shot if of_a_shot else submission
    type(row).objects.filter(pk=row.pk).update(**{item: 'ASSEMBLING'})
    assert _delete(admin_client, asset) == REFUSED
    assert SequenceSubmission.objects.filter(pk=submission.pk).exists()
    type(row).objects.filter(pk=row.pk).update(**{item: 'ERROR'})
    assert _delete(admin_client, asset) == (204, None)
    assert not Asset.objects.filter(pk=asset.pk).exists()


@pytest.mark.parametrize('kind', ['tiled-image', 'animation-frame'])
def test_899_a_scene_is_refused_while_its_tiles_are_joined(admin_client, project, asset, kind):
    if kind == 'tiled-image':
        row = TiledJob.objects.create(project=project, asset=asset, name='Tiled', final_resolution_x=64,
                                      final_resolution_y=64, tile_count_x=2, tile_count_y=2)
    else:
        row = AnimationFrame.objects.create(animation=make_animation(project, asset), frame_number=1)
    rows = type(row).objects.filter(pk=row.pk)
    rows.update(status='ASSEMBLING')
    assert _delete(admin_client, asset) == REFUSED
    assert rows.exists()
    rows.update(status='ERROR')
    assert _delete(admin_client, asset) == (204, None)
    assert not rows.exists()


def test_899_a_build_of_another_scene_does_not_matter(admin_client, project, asset):
    other = Asset.objects.create(project=project, name='OtherScene', blend_file=asset.blend_file.name)
    make_video(make_animation(project, other), 'ASSEMBLING')
    assert _delete(admin_client, asset) == (204, None)
    assert AnimationVideo.objects.count() == 1
