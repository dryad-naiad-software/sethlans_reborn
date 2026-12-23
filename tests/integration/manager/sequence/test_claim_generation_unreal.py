# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The claim check on Unreal worker writes (issue #224): release, frames and the idempotent re-claim."""

import pytest

from workers.models import Job, JobStatus, SequenceFrame

from ..claim_client import CLAIM_META
from ..unreal_helpers import unreal_asset
from ..unreal_pilot_helpers import JOBS, claim, claimed_pilot
from .submission_helpers import claimed_piece, png_file


@pytest.fixture
def asset(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    return unreal_asset()


def _release(client, job_pk, generation):
    return client.post(f'{JOBS}{job_pk}/release/', {'reason': 'shutdown'}, format='json',
                       **{CLAIM_META: str(generation)})


@pytest.mark.django_db
def test_release_of_an_earlier_claim_is_refused(admin_client, asset, worker_with_token):
    """#224: after a release and a new claim, the old attempt cannot release the job."""
    worker, client = worker_with_token
    pilot = claimed_pilot(admin_client, asset, worker, client)
    assert _release(client, pilot.pk, 1).status_code == 200
    assert claim(client, pilot, worker).data['claim_generation'] == 2

    stale = _release(client, pilot.pk, 1)

    assert (stale.status_code, stale.data) == (409, {'error': 'Job is not rendering on this worker.'})
    assert Job.objects.get(pk=pilot.pk).status == JobStatus.RENDERING
    assert _release(client, pilot.pk, 2).status_code == 200


@pytest.mark.django_db
def test_a_frame_of_an_earlier_claim_is_refused(admin_client, asset, worker_with_token):
    """#224: a late frame upload stores nothing."""
    worker, client = worker_with_token
    _submission, piece = claimed_piece(admin_client, asset, worker, client)
    Job.objects.filter(pk=piece.pk).update(claim_generation=2)  # claimed again since

    resp = client.post(f'{JOBS}{piece.pk}/frames/', {'frame': str(piece.start_frame), 'file': png_file()},
                       format='multipart', **{CLAIM_META: '1'})

    assert resp.status_code == 409, resp.data
    assert not SequenceFrame.objects.exists()


@pytest.mark.django_db
def test_idempotent_reclaim_keeps_the_claim(admin_client, asset, worker_with_token):
    """#224: a retried claim (lost answer) is the same attempt, so its number stays good."""
    worker, client = worker_with_token
    pilot = claimed_pilot(admin_client, asset, worker, client)

    again = claim(client, pilot, worker)

    assert (again.status_code, again.data['claim_generation']) == (200, 1)
    assert _release(client, pilot.pk, 1).status_code == 200
