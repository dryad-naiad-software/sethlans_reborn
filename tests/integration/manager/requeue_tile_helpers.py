# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Failed tile assemblies for the requeue and retry tests (issue #642): real files, real assembler."""

import io
import zlib
from pathlib import Path

import pytest
from django.core.files.base import ContentFile
from PIL import Image

from workers import image_assembler
from workers.models import (
    Animation, AnimationFrame, AnimationFrameStatus, Job, JobStatus, TiledJob, TiledJobStatus,
)


@pytest.fixture
def media_root(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


def png(size):
    buf = io.BytesIO()
    Image.effect_noise(size, 60).save(buf, format='PNG')
    return buf.getvalue()


def finish_tiles(jobs):
    """Each tile DONE with a real 32x32 output, without signals."""
    for job in jobs:
        job.output_file.save('tile.png', ContentFile(png((32, 32))), save=False)
        Job.objects.filter(pk=job.pk).update(status=JobStatus.DONE, output_file=job.output_file.name)


def tile_path(job):
    return Path(Job.objects.get(pk=job.pk).output_file.path)


def _no_record(job):
    Job.objects.filter(pk=job.pk).update(output_file='')


def _gone(job):
    tile_path(job).unlink()


def _garbage(job):
    tile_path(job).write_bytes(b'not an image')


def _truncated(job):
    path = tile_path(job)
    path.write_bytes(path.read_bytes()[:-200])  # the header and size are still right


def _bad_chunk(job):
    path = tile_path(job)
    data = path.read_bytes()  # a damaged chunk before the last one: Pillow raises ValueError, not OSError
    path.write_bytes(data[:-12] + b'\0\0\0\x02pHYsab' + zlib.crc32(b'pHYsab').to_bytes(4, 'big') + data[-12:])


def _wrong_size(job):
    tile_path(job).write_bytes(png((31, 32)))


DAMAGE = {
    'no-record': _no_record, 'file-gone': _gone, 'not-an-image': _garbage,
    'truncated': _truncated, 'bad-chunk': _bad_chunk, 'wrong-size': _wrong_size,
}


def tiles_of(parent):
    jobs = parent.jobs if isinstance(parent, TiledJob) else parent.tile_jobs
    return list(jobs.order_by('name'))


def fail_tiled(job):
    """Run the real assembly over the damaged tiles; the tiled job ends in ERROR."""
    TiledJob.objects.filter(pk=job.pk).update(status=TiledJobStatus.ASSEMBLING)
    image_assembler.assemble_tiled_job_image(job.pk)
    job.refresh_from_db()
    assert job.status == TiledJobStatus.ERROR, job.error_message
    return job


def fail_frame(frame):
    AnimationFrame.objects.filter(pk=frame.pk).update(status=AnimationFrameStatus.ASSEMBLING)
    image_assembler.assemble_animation_frame_image(frame.pk)
    frame.refresh_from_db()
    assert frame.status == AnimationFrameStatus.ERROR, frame.error_message
    return frame


@pytest.fixture
def tiled(media_root, admin_client, project, asset):
    """A 2x2 tiled job with every tile rendered."""
    resp = admin_client.post('/api/tiled-jobs/', {
        'name': 'BadTiles', 'project': str(project.pk), 'asset_id': asset.pk,
        'final_resolution_x': 64, 'final_resolution_y': 64, 'tile_count_x': 2, 'tile_count_y': 2,
    }, format='json')
    assert resp.status_code == 201, resp.data
    job = TiledJob.objects.get(pk=resp.data['id'])
    finish_tiles(job.jobs.all())
    return job


@pytest.fixture
def anim(media_root, admin_client, project, asset):
    """A two-frame 2x2 tiled animation with every tile rendered."""
    resp = admin_client.post('/api/animations/', {
        'name': 'BadFrames', 'project': str(project.pk), 'asset_id': asset.pk, 'start_frame': 1, 'end_frame': 2,
        'output_file_pattern': '//render/####.png', 'tiling_config': '2x2',
        'render_settings': {'render.resolution_x': 64, 'render.resolution_y': 64},
    }, format='json')
    assert resp.status_code == 201, resp.data
    animation = Animation.objects.get(pk=resp.data['id'])
    finish_tiles(animation.jobs.all())
    Animation.objects.filter(pk=animation.pk).update(status=JobStatus.RENDERING)
    return animation
