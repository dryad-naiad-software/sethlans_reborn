# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Shared helpers for the animation video build tests (video-output spec,
chunk 3).  Not a test module.

:func:`created` posts an animation (its frame jobs are spawned on create);
:func:`done_frames` writes a PNG per frame under ``MEDIA_ROOT`` and marks
the frame jobs DONE with ``update()`` (no signals); :func:`assemble` sets
the video ASSEMBLING and runs the build in the test's thread.
"""

from PIL import Image

from workers.models import Animation, Job
from workers.video_assembler import assemble_animation_video

from .sequence.submission_helpers import ffmpeg_ready

ANIMATIONS = '/api/animations/'


def payload(project, asset, video=None, render_settings=None, end=3):
    body = {
        'name': 'RateAnim', 'project': project.pk, 'asset_id': asset.pk,
        'output_file_pattern': 'frame_####.png', 'start_frame': 1, 'end_frame': end, 'frame_step': 1,
        'render_settings': {'render.image_settings.file_format': 'PNG', **(render_settings or {})},
    }
    if video is not None:
        body['video_settings'] = video
    return body


def created(admin_client, project, asset, **kwargs):
    with ffmpeg_ready():
        response = admin_client.post(ANIMATIONS, payload(project, asset, **kwargs), format='json')
    assert response.status_code == 201, response.data
    return Animation.objects.get(pk=response.data['id'])


def done_frames(animation, media, frames, size=(65, 49)):
    """Write ``frames/<n>.png`` per frame number in ``frames`` and mark those frame jobs DONE."""
    (media / 'frames').mkdir(parents=True, exist_ok=True)
    for number in frames:
        Image.new('RGB', size, (number * 40 % 256, 20, 200)).save(media / 'frames' / f'{number}.png')
        Job.objects.filter(animation=animation, start_frame=number).update(
            status='DONE', output_file=f'frames/{number}.png')


def assemble(animation):
    Animation.objects.filter(pk=animation.pk).update(video_status='ASSEMBLING')
    with ffmpeg_ready():
        assemble_animation_video(animation.pk)
    animation.refresh_from_db()
    return animation
