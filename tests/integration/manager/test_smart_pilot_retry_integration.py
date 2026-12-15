# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: the admin measurement retry under the smart pilot
(``services/unreal_retry.py``; FR-MT-P-4, UP-5).

Covers: a retry without ``remeasure`` plans the failed pair again, so a
lead's ``fits`` result gives it a reference-derived record and no pilot;
a retry with ``remeasure`` always pilots, also a pair that has a derived
record.
"""

import pytest

from workers.models import UnrealMeasurement

from .machine_test_helpers import locked_ensure, pair_record, render_job
from .smart_pilot_helpers import LEAD_MB, SMALL_MB, derived_of, lead_fits, machine, pilot_workers
from .unreal_helpers import unreal_asset

pytestmark = pytest.mark.django_db


def _retry(admin_client, job, **body):
    return admin_client.post(f'/api/projects/{job.asset.project_id}/unreal-measurement/retry/',
                             {'job_id': job.pk, **body}, format='json')


@pytest.fixture
def farm(make_worker_client):
    """A job, a lead with a ``fits`` result and a 16 GB machine; ``(job, lead, small)``."""
    job = render_job(unreal_asset())
    lead, _lead_client = machine(make_worker_client, 'sp-lead', LEAD_MB)
    small, _small_client = machine(make_worker_client, 'sp-small', SMALL_MB)
    lead_fits(job.asset, job.unreal_target_sha256, lead)
    return job, lead, small


def test_a_retry_replans_a_failed_pair_through_the_reference(admin_client, farm):
    """FR-MT-P-4, UP-5 step 2: without ``remeasure`` the failed pair gets a reference-derived record, no pilot."""
    job, lead, small = farm
    failed = pair_record(job.asset, job.unreal_target_sha256, small, pilot='ERROR', error='boom')
    pilots_before = pilot_workers(job.asset)
    resp = _retry(admin_client, job)
    assert resp.status_code == 201, resp.data
    record = derived_of(job.asset, job.unreal_target_sha256, small)
    assert (record.verdict_source, record.pilot_job_id, resp.data['measurement_id']) == ('reference', None, record.pk)
    assert resp.data['pilot_job_id'] is None
    assert UnrealMeasurement.objects.get(pk=failed.pk).current is False
    assert pilot_workers(job.asset) == sorted(pilots_before)


def test_a_remeasure_retry_always_pilots(admin_client, farm):
    """FR-MT-P-4, UP-5: with ``remeasure`` the pair that has a derived record is measured by a pilot of its own."""
    job, lead, small = farm
    assert locked_ensure(job.asset) == []
    derived = derived_of(job.asset, job.unreal_target_sha256, small)
    assert derived.verdict_source == 'reference'
    resp = _retry(admin_client, job, remeasure=True, worker=small.pk)
    assert resp.status_code == 201, resp.data
    record = derived_of(job.asset, job.unreal_target_sha256, small)
    assert record.pk != derived.pk and (record.verdict_source, record.remeasure) == ('', True)
    assert record.pilot_job_id == resp.data['pilot_job_id'] and record.pilot_job.target_worker_id == small.pk
    assert UnrealMeasurement.objects.get(pk=derived.pk).current is False
