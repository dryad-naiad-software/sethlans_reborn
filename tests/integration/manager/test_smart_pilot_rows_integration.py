# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: the machine rows of the smart pilot (UP-11).

Covers: ``reference_name`` is the reference worker's ``name`` (not its
hostname) and falls back to the reference result's stored
``worker_hostname`` once that worker was removed; the rows cost the same
number of queries for one reference-derived row as for three; a not-tried
pair held by the wait names the lead in ``waiting_for``, and the lead
itself and the other rows have null.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from .machine_test_helpers import locked_ensure, pair_record, render_job
from .machine_rows_helpers import machines, row_of
from .smart_pilot_helpers import LEAD_MB, SMALL_MB, lead_fits, machine
from .unreal_helpers import unreal_asset

pytestmark = pytest.mark.django_db
LEAD_NAME = 'Render-Lead'


@pytest.fixture
def job(db):
    return render_job(unreal_asset())


@pytest.fixture
def lead(make_worker_client):
    return machine(make_worker_client, 'sp-lead-host', LEAD_MB, name=LEAD_NAME)[0]


def _small(make_worker_client, number):
    return machine(make_worker_client, f'sp-small-{number}', SMALL_MB)[0]


def test_reference_name_is_the_reference_workers_name(admin_client, job, lead, make_worker_client):
    """UP-11: a reference-derived row names the reference worker by ``name``, never its hostname."""
    small = _small(make_worker_client, 1)
    lead_fits(job.asset, job.unreal_target_sha256, lead)
    locked_ensure(job.asset)
    rows = machines(admin_client, job)
    derived = row_of(rows, small)
    assert (derived['state'], derived['reference_name'], derived['waiting_for']) == ('fits', LEAD_NAME, None)
    assert lead.hostname != LEAD_NAME
    assert row_of(rows, lead)['reference_name'] is None


def test_a_removed_reference_worker_is_named_by_its_stored_hostname(admin_client, job, lead, make_worker_client):
    """UP-11: with the reference worker removed, ``reference_name`` is the reference result's stored hostname."""
    small = _small(make_worker_client, 1)
    lead_fits(job.asset, job.unreal_target_sha256, lead)
    locked_ensure(job.asset)
    lead.delete()
    assert row_of(machines(admin_client, job), small)['reference_name'] == 'sp-lead-host'


def test_reference_names_cost_no_query_per_row(admin_client, job, lead, make_worker_client):
    """UP-11: the rows take the same queries for one reference-derived row as for three."""
    smalls = [_small(make_worker_client, 1)]
    lead_fits(job.asset, job.unreal_target_sha256, lead)
    locked_ensure(job.asset)

    def queries():
        with CaptureQueriesContext(connection) as ctx:
            rows = machines(admin_client, job)
        return len(ctx), rows

    one, _rows = queries()
    smalls += [_small(make_worker_client, number) for number in (2, 3)]
    locked_ensure(job.asset)
    three, rows = queries()
    assert [row_of(rows, worker)['reference_name'] for worker in smalls] == [LEAD_NAME] * 3
    assert three == one


def test_a_waiting_pair_names_the_lead(admin_client, job, lead, make_worker_client):
    """UP-11, UP-5 step 4: the not-tried pair has ``waiting_for`` = the lead's name; the lead and other rows null."""
    small = _small(make_worker_client, 1)
    locked_ensure(job.asset)
    rows = machines(admin_client, job)
    waiting = row_of(rows, small)
    assert (waiting['state'], waiting['waiting_for'], waiting['reference_name']) == ('not_tried', LEAD_NAME, None)
    testing = row_of(rows, lead)
    assert (testing['state'], testing['waiting_for'], testing['reference_name']) == ('testing', None, None)


@pytest.mark.parametrize('reason', ['', 'no_spill_check', 'job_failed', 'driver_changed'])
def test_the_row_carries_the_stale_reason(admin_client, job, make_worker_client, reason):
    """UP-9, RT-3, UP-11: ``stale_reason`` is always present (empty when none) and names why a result is due a re-test."""
    worker = _small(make_worker_client, 1)
    pair_record(job.asset, job.unreal_target_sha256, worker, verdict='fits', stale=reason)
    row = row_of(machines(admin_client, job), worker)
    assert row['stale_reason'] == reason
    assert row['state'] == ('retest_due' if reason else 'fits')
