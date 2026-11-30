# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Shared helpers for the animation video tests (video-output spec, chunks 3
and 4).  Not a test module.

:func:`created` posts an animation (its frame jobs are spawned on create);
:func:`done_frames` writes a PNG per frame under ``MEDIA_ROOT`` and marks
the frame jobs DONE with ``update()`` (no signals); :func:`video_of` is the
animation's first video row; :func:`assemble` sets a video ASSEMBLING and
runs its build in the test's thread; :func:`video_lock_order` checks the
VO-VID lock rule in captured SQL (same animation, same transaction).
"""

import re

from django.db import connection
from django.test.utils import CaptureQueriesContext
from PIL import Image

from tests.row_lock_sql import captured_sql
from workers.models import Animation, AnimationVideo, Job
from workers.models.upload_paths import animation_video_name
from workers.video_assembler import assemble_animation_video

from .sequence.submission_helpers import ffmpeg_ready

ANIMATIONS = '/api/animations/'
VIDEOS = '/api/animation-videos/'
NTSC = {'preset': 'web_h264', 'framerate': [24000, 1001]}
SETTINGS = {'preset': 'web_h264', 'framerate': 24, 'container': 'mp4', 'codec': 'libx264', 'crf': 23}
ANIMATION_LOCK = 'UPDATE "workers_animation" SET'
VIDEO_TABLE = '"workers_animationvideo"'
_SAVEPOINT = re.compile(r'^(?P<verb>SAVEPOINT|RELEASE SAVEPOINT|ROLLBACK TO SAVEPOINT) "?(?P<name>[\w]+)"?')
_LOCKED_PK = re.compile(r'"workers_animation"\."id" = (?P<pk>\d+)')


def payload(project, asset, video=None, render_settings=None, end=3, name='RateAnim'):
    body = {
        'name': name, 'project': project.pk, 'asset_id': asset.pk,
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


def done_animation(animation):
    """Mark the animation DONE (``update()``, no signals)."""
    Animation.objects.filter(pk=animation.pk).update(status='DONE')


def video_of(animation):
    return AnimationVideo.objects.filter(animation=animation).order_by('pk').first()


def assemble(video):
    AnimationVideo.objects.filter(pk=video.pk).update(status='ASSEMBLING')
    with ffmpeg_ready():
        assemble_animation_video(video.pk)
    video.refresh_from_db()
    return video


def make_animation(project, asset, status='DONE', file_format='PNG'):
    return Animation.objects.create(
        project=project, asset=asset, name='Video Anim', status=status,
        output_file_pattern='frame_####.png', start_frame=1, end_frame=3,
        render_settings={'render.image_settings.file_format': file_format},
    )


def make_video(animation, status, name=''):
    return AnimationVideo.objects.create(animation=animation, settings=dict(SETTINGS), status=status, file=name)


def store_video(media, animation, video, data=b'video'):
    """Write the video's file at its VO-VID-10 name and record it."""
    name = animation_video_name(animation, video.pk, 'mp4')
    (media / name).parent.mkdir(parents=True, exist_ok=True)
    (media / name).write_bytes(data)
    AnimationVideo.objects.filter(pk=video.pk).update(file=name)
    return name


def _transactions(statements):
    """``(outermost open savepoint or None, statement)`` per captured statement.

    Under the test's own transaction every ``atomic()`` of the code is a
    savepoint; the outermost one open is the code's transaction.
    """
    open_points = []
    for text in statements:
        match = _SAVEPOINT.match(text)
        if match is None:
            yield (open_points[0] if open_points else None), text
        elif match['verb'] == 'SAVEPOINT':
            open_points.append(match['name'])
        elif match['verb'] == 'RELEASE SAVEPOINT' and match['name'] in open_points:
            del open_points[open_points.index(match['name']):]


def video_lock_order(action, animation_pk):
    """Run ``action()``; return how many video rows it wrote, after asserting the VO-VID lock rule.

    Every write of the video table runs in a transaction that has already
    write-locked the Animation row ``animation_pk`` (``lock_parent``'s
    zero-row UPDATE).
    """
    with CaptureQueriesContext(connection) as ctx:
        action()
    locked, writes = set(), 0
    for transaction_id, text in _transactions(captured_sql(ctx)):
        if text.startswith(ANIMATION_LOCK):
            pk = _LOCKED_PK.search(text)
            if pk is not None and int(pk['pk']) == animation_pk:
                locked.add(transaction_id)
        elif VIDEO_TABLE in text and text.split(None, 1)[0] in ('UPDATE', 'INSERT', 'DELETE'):
            assert transaction_id is not None and transaction_id in locked, text
            writes += 1
    assert writes, 'no video row was written'
    return writes
