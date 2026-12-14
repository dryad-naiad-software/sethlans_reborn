# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Integration test: manager-made sequence jobs are created with ``queued_at`` equal to ``submitted_at`` (RT-11)."""

import pytest

from workers.models import Job

from ..unreal_helpers import unreal_asset
from .build_helpers import version


@pytest.mark.django_db
def test_pieces_sound_and_shot_discovery_queue_at_their_creation_time(admin_client, settings, tmp_path,
                                                                      worker_with_token):
    """RT-11: the ``shots`` job, the pieces and the audio jobs get the same ``now`` for both fields."""
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    worker, client = worker_with_token
    version(admin_client, unreal_asset(), worker, client, sound=True)

    jobs = list(Job.objects.filter(unreal_kind__in=('shots', 'render', 'audio')))

    assert {job.unreal_kind for job in jobs} == {'shots', 'render', 'audio'}
    assert all(job.queued_at == job.submitted_at for job in jobs)
