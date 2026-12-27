# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: a memory result never serves a machine of the other operating system (#751, UL-MGR-4).

The same shot needs a different amount of memory on Windows and Linux, so leads and references are chosen per
card vendor **and** system.
"""

import pytest

from workers.models import UnrealMeasurement
from workers.services import machine_plan

from .machine_test_helpers import heartbeat, render_job
from .smart_pilot_helpers import LEAD_MB, SMALL_MB, derived_of, lead_fits, machine, pilot_workers
from .unreal_helpers import caps, unreal_asset

pytestmark = pytest.mark.django_db


@pytest.fixture
def farm(make_worker_client):
    """A big and a small machine of one card vendor."""
    return machine(make_worker_client, 'sys-lead', LEAD_MB), machine(make_worker_client, 'sys-small', SMALL_MB)


def _system(worker, system):
    worker.unreal_capabilities = caps(system=system)
    worker.save(update_fields=['unreal_capabilities', 'last_seen'])


@pytest.mark.parametrize('system, borrowed', [('windows', True), ('linux', False)])
def test_a_result_of_the_other_system_is_not_borrowed(farm, system, borrowed, django_capture_on_commit_callbacks):
    """#751, UL-MGR-4: the small machine tests itself when the big one's result comes from another system."""
    (lead, _lead_client), (small, client) = farm
    _system(small, system)
    job = render_job(unreal_asset())
    lead_fits(job.asset, job.unreal_target_sha256, lead)
    heartbeat(client, small, django_capture_on_commit_callbacks)
    record = derived_of(job.asset, job.unreal_target_sha256, small)
    assert (record.verdict_source == 'reference') is borrowed
    assert pilot_workers(job.asset) == ([] if borrowed else [small.pk])


def test_each_system_has_its_own_lead(farm, django_capture_on_commit_callbacks):
    """#751, UL-MGR-4: the small Linux machine does not wait for the bigger Windows one."""
    (lead, lead_client), (small, client) = farm
    _system(small, 'linux')
    job = render_job(unreal_asset())
    heartbeat(client, small, django_capture_on_commit_callbacks)
    assert pilot_workers(job.asset) == [small.pk]
    heartbeat(lead_client, lead, django_capture_on_commit_callbacks)
    assert pilot_workers(job.asset) == sorted([lead.pk, small.pk])


def test_a_result_of_a_machine_without_a_system_is_no_reference(farm):
    """#751, UL-MGR-4: neither for a machine with a system nor for another one without."""
    (lead, _lead_client), _small = farm
    job = render_job(unreal_asset())
    lead_fits(job.asset, job.unreal_target_sha256, lead)
    rows = UnrealMeasurement.objects.filter(asset=job.asset).values(*machine_plan._FIELDS)
    assert len(machine_plan.references(rows)) == 1
    _system(lead, '')
    assert machine_plan.references(rows.all()) == {}
