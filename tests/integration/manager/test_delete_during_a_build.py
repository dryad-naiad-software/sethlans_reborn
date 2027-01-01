# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A delete and a build that reads or writes the same files (#929): one piece of
a render is not deleted while a file is made from it, and a render deleted
while its thumbnail is made leaves none.
"""
from unittest import mock

import pytest

from workers import image_assembler
from workers.models import AnimationFrame, AnimationVideo, Job, TiledJob
from workers.services.deleted_piece import STILL_BUILDING

from .delete_lock_helpers import sequence_rows
from .estimate_helpers import add_pieces, animation, tiled_job
from .requeue_tile_helpers import media_root, tiled
from .unreal_helpers import unreal_asset

__all__ = ['media_root', 'tiled']

pytestmark = pytest.mark.django_db


def _assembling(scene, kind):
    """A piece, the row whose file is built from it, and that row's state field."""
    if kind == 'tile':
        row = tiled_job(scene, {'status': 'DONE'})
        return row.jobs.get(), row, 'status'
    row = animation(scene, {'status': 'DONE'})
    if kind == 'video':
        return row.jobs.get(), AnimationVideo.objects.create(animation=row, settings={}), 'status'
    if kind == 'frame tile':
        frame = AnimationFrame.objects.create(animation=row, frame_number=2)
        return add_pieces(scene, [{'status': 'DONE', 'animation': row}], animation_frame=frame)[0], frame, 'status'
    asset = unreal_asset()
    _, [version] = sequence_rows(asset, [1])
    job = Job.objects.create(asset=asset, name='Sound', status='DONE', renderer='UNREAL', unreal_kind='audio',
                             sequence_submission=version, start_frame=0, end_frame=9)
    return job, version.shots.create(index=1, start_frame=0, end_frame=10), 'sound_status'


@pytest.mark.parametrize('kind', ['tile', 'frame tile', 'video', 'sound'])
def test_a_piece_stays_while_something_is_built_from_it(admin_client, asset, media_root, kind,
                                                        django_capture_on_commit_callbacks):
    """#929: the build reads the file that the delete would remove, so the delete is refused until it has ended."""
    job, built, field = _assembling(asset, kind)
    name = f'assets/{job.asset.project_id}/outputs/x/1.png'
    Job.objects.filter(pk=job.pk).update(output_file=name)
    path = media_root / name
    path.parent.mkdir(parents=True)
    path.write_bytes(b'picture')
    type(built).objects.filter(pk=built.pk).update(**{field: 'ASSEMBLING'})
    with django_capture_on_commit_callbacks(execute=True):
        response = admin_client.delete(f'/api/jobs/{job.pk}/')
    assert (response.status_code, response.data) == (409, {'error': STILL_BUILDING})
    assert path.is_file() and Job.objects.filter(pk=job.pk).exists()
    type(built).objects.filter(pk=built.pk).update(**{field: 'DONE'})
    with django_capture_on_commit_callbacks(execute=True):
        assert admin_client.delete(f'/api/jobs/{job.pk}/').status_code == 204
    assert not path.exists()


def test_a_render_deleted_while_its_thumbnail_is_made_leaves_no_file(tiled, media_root):
    """#929: the joined picture's thumbnail is removed again when its row is gone."""
    TiledJob.objects.filter(pk=tiled.pk).update(status='ASSEMBLING')
    real = image_assembler.generate_thumbnail

    def meanwhile(picture):
        content = real(picture)
        TiledJob.objects.filter(pk=tiled.pk).delete()
        return content

    with mock.patch.object(image_assembler, 'generate_thumbnail', meanwhile):
        image_assembler.assemble_tiled_job_image(tiled.pk)
    assert not TiledJob.objects.filter(pk=tiled.pk).exists()
    assert [path for path in media_root.rglob('*thumbnail*') if path.is_file()] == []
