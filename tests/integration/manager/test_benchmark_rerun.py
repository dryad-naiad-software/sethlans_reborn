# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: Run again, ``POST /api/heartbeat/{uuid}/rerun-benchmarks/`` (BM-15).
"""

import uuid

import pytest
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from workers.models import DeviceBenchmark

from tests.unit.manager.card_report_helpers import KEY
from .benchmark_helpers import REPORT, _open_benchmark_gate, prepare, report, seed  # noqa: F401
from .job_retry_helpers import blender_job, blender_worker
from .unreal_pilot_helpers import claim

pytestmark = pytest.mark.django_db


@pytest.fixture
def fleet(make_worker_client):
    worker, client = blender_worker(make_worker_client, 'rerun-a')
    prepare(worker)
    seed(worker, KEY)
    seed(worker, 'cpu')
    return worker, client


def _url(worker):
    return f'/api/heartbeat/{worker.uuid}/rerun-benchmarks/'


def test_run_again_raises_the_epoch_and_deletes_the_rows(admin_client, fleet):
    """BM-15: the epoch goes up by one and every row of the worker goes."""
    worker, _client = fleet

    resp = admin_client.post(_url(worker))

    assert resp.status_code == 200 and resp.json() == {'benchmark_epoch': 1}
    worker.refresh_from_db()
    assert worker.benchmark_epoch == 1 and not DeviceBenchmark.objects.filter(worker=worker).exists()


def test_a_worker_token_and_a_staff_token_are_refused(admin_user, fleet):
    """BM-15: session and CSRF only (``IsAdminSession``)."""
    worker, worker_client = fleet
    staff = APIClient()
    staff.credentials(HTTP_AUTHORIZATION=f'Token {Token.objects.create(user=admin_user).key}')

    assert worker_client.post(_url(worker)).status_code == 403
    assert staff.post(_url(worker)).status_code == 401  # a DRF Token of a person is no credential (UR-SI-3)

    worker.refresh_from_db()
    assert worker.benchmark_epoch == 0 and DeviceBenchmark.objects.filter(worker=worker).count() == 2


def test_an_unknown_uuid_is_404(admin_client):
    """BM-15: the uuid is resolved once; none is a 404."""
    assert admin_client.post(f'/api/heartbeat/{uuid.uuid4()}/rerun-benchmarks/').status_code == 404


def test_a_report_started_before_run_again_is_refused(admin_client, fleet):
    """BM-15, BM-13: the old epoch cannot bring a deleted row back."""
    worker, client = fleet
    stale = report(worker, KEY)
    admin_client.post(_url(worker))

    resp = client.post(REPORT, stale, format='json')

    assert resp.status_code == 409 and not DeviceBenchmark.objects.filter(worker=worker).exists()


def test_the_next_claim_waits_for_a_new_row(admin_client, fleet, asset):
    """BM-15, BM-10, BM-18: no Blender claim until a new row is stored."""
    worker, client = fleet
    admin_client.post(_url(worker))
    job = blender_job(asset)
    assert claim(client, job, worker).status_code == 409

    worker.refresh_from_db()
    assert client.post(REPORT, report(worker, KEY), format='json').status_code == 200

    assert claim(client, job, worker).status_code == 200
