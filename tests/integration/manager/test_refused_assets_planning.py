# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: the memory-test plan leaves out a machine that refuses a project (#751, UL-PIC-4).

A worker reports ``refused_assets`` until its restart: it would decline every test of that project, so
none may be made for it, and it may not be the machine the others wait for.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from workers.models import Job, UnrealMeasurement, Worker

from .machine_test_helpers import heartbeat, render_job
from .machine_verdict_helpers import poll_ids
from .smart_pilot_helpers import LEAD_MB, SMALL_MB, machine, pilot_workers
from .unreal_helpers import caps, unreal_asset
from .unreal_pilot_helpers import pilots

pytestmark = pytest.mark.django_db
REFUSED_NOTE = "Every online machine that could take it refuses this project until its worker is restarted."


@pytest.fixture
def lead(make_worker_client):
    """The machine with the bigger card; ``(worker, client)``."""
    return machine(make_worker_client, 'refusing-lead', LEAD_MB)


@pytest.fixture
def job(lead):
    return render_job(unreal_asset())


@pytest.fixture
def beat(django_capture_on_commit_callbacks):
    return lambda worker, client: heartbeat(client, worker, django_capture_on_commit_callbacks)


def _refuse(worker, *assets):
    Worker.objects.filter(pk=worker.pk).update(unreal_capabilities={**caps(), 'refused_assets': list(assets)})


def _statuses(asset):
    return [pilot.status for pilot in pilots(asset)]


def test_no_test_is_made_until_the_list_is_empty_again(admin_client, lead, job, beat):
    """#751: only the refused project is left out, and the empty list after a restart brings it back."""
    other = render_job(unreal_asset(name='Other', archive_path='incoming/other.zip'), name='Other')
    _refuse(lead[0], job.asset_id)
    beat(*lead)
    assert pilot_workers(job.asset) == [] and pilot_workers(other.asset) == [lead[0].pk]
    assert admin_client.get(f'/api/jobs/{job.pk}/').data['routing_note'] == REFUSED_NOTE
    _refuse(lead[0])
    beat(*lead)
    assert pilot_workers(job.asset) == [lead[0].pk]


def test_a_queued_test_is_canceled_and_made_again_after_the_restart(lead, job, beat):
    """#751: the pair is "not tried" again, not failed."""
    beat(*lead)
    [pilot] = pilots(job.asset)
    assert pilot.pk in poll_ids(lead[1])
    _refuse(lead[0], job.asset_id)
    assert pilot.pk not in poll_ids(lead[1])
    beat(*lead)
    assert _statuses(job.asset) == ['CANCELED']
    assert not UnrealMeasurement.objects.filter(asset=job.asset, current=True).exists()
    _refuse(lead[0])
    beat(*lead)
    assert sorted(_statuses(job.asset)) == ['CANCELED', 'QUEUED']


def test_the_next_machine_becomes_the_lead(make_worker_client, lead, job, beat):
    """#751, UP-5: the smaller machine does not wait for a test the bigger one never does."""
    small = machine(make_worker_client, 'willing-small', SMALL_MB)
    beat(*small)
    assert pilot_workers(job.asset) == [lead[0].pk]
    _refuse(lead[0], job.asset_id)
    beat(*small)
    assert list(Job.objects.filter(asset=job.asset, unreal_kind='pilot', status='QUEUED').values_list(
        'target_worker', flat=True)) == [small[0].pk]


def test_the_poll_costs_no_more_queries(lead, job, django_assert_num_queries):
    """#751: the list is read from the worker's own row, which the poll has."""
    assert poll_ids(lead[1]) == []                            # not tested yet, so nothing is offered either way
    with CaptureQueriesContext(connection) as before:
        poll_ids(lead[1])
    _refuse(lead[0], job.asset_id)
    with django_assert_num_queries(len(before.captured_queries)):
        assert poll_ids(lead[1]) == []
