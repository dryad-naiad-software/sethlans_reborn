# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""A tile deleted from a canceled render leaves the render canceled (#874, #862)."""

import pytest

from workers.models import AnimationFrame, Job, JobStatus

from .estimate_helpers import done, tiled_job, waiting
from .requeue_tile_helpers import anim, media_root
from .test_cancel_render import act, state
from .test_project_cards import put
from .worker_write_race_helpers import JOBS_URL

__all__ = ['anim', 'media_root']
pytestmark = pytest.mark.django_db


@pytest.mark.parametrize('kind', ['tiled', 'animation in tiles'])
def test_a_tile_deleted_from_a_canceled_render(admin_client, asset, anim, kind):
    """#874, #862: the render stays CANCELED; the missing tile does not make it ERROR."""
    if kind == 'tiled':
        row = put(tiled_job(asset, done(5), *waiting(3)), 'RENDERING')
        tile = row.jobs.order_by('pk').last()
    else:
        row, frame = anim, anim.frames.order_by('frame_number').last()
        AnimationFrame.objects.filter(animation=anim).exclude(pk=frame.pk).update(status='DONE')
        tile = frame.tile_jobs.order_by('pk').first()
        Job.objects.filter(pk=tile.pk).update(status=JobStatus.QUEUED)
    assert act(admin_client, row).status_code == 200
    row.refresh_from_db()
    ended = row.completed_at
    assert admin_client.delete(f'{JOBS_URL}{tile.pk}/').status_code == 204
    assert (state(row), row.completed_at, row.error_message) == (JobStatus.CANCELED, ended, '')
