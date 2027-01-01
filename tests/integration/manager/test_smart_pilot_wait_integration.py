# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: a pair that waits for its vendor's lead test (UP-5 step 4, UP-13).

Covers: the wait ends 3,600 s after the lead's record was created, not
before; while the project is paused it never ends, and after a resume it
counts from the resume (``pause_changed_at``); a waiting pair takes no
``lock_project`` and no ``lock_workers`` in the heartbeat sweep and
writes nothing.  The clock is the record's ``created_at`` (moved back, no
sleeps).
"""

from datetime import timedelta

import pytest
from django.utils import timezone

from workers.models import Asset, Job, Project, UnrealMeasurement
from workers.services import machine_sweep

from .fits_nowhere_helpers import sweep_sql
from .machine_test_helpers import heartbeat, render_job
from .smart_pilot_helpers import LEAD_MB, SMALL_MB, derived_of, machine, pilot_workers, set_clock
from .unreal_helpers import unreal_asset
from .unreal_pilot_helpers import pilots

pytestmark = pytest.mark.django_db
OLD = 7300  # seconds: the lead's test is older than the cap in every case below


@pytest.fixture
def waiting(make_worker_client, django_capture_on_commit_callbacks):
    """A QUEUED job, a lead whose pilot is QUEUED and a 16 GB machine waiting for it (it has no record)."""
    job = render_job(unreal_asset())
    lead, lead_client = machine(make_worker_client, 'sp-lead', LEAD_MB)
    small, small_client = machine(make_worker_client, 'sp-small', SMALL_MB)
    heartbeat(small_client, small, django_capture_on_commit_callbacks)
    assert pilot_workers(job.asset) == [lead.pk]
    lead_record = derived_of(job.asset, job.unreal_target_sha256, lead)
    return job, lead, lead_record, small, small_client


def _small_pilots(job, small):
    return [pilot for pilot in pilots(job.asset) if pilot.target_worker_id == small.pk]


@pytest.mark.parametrize('age, pilots_now', [(3590, 0), (3610, 1)], ids=['3590-s-waits', '3610-s-pilots'])
def test_the_wait_runs_out_after_3600_seconds(waiting, age, pilots_now, django_capture_on_commit_callbacks):
    """UP-5 step 4: the wait counts from the lead record's ``created_at`` and ends at 3,600 s with a pilot."""
    job, _lead, lead_record, small, small_client = waiting
    set_clock(lead_record, age)
    heartbeat(small_client, small, django_capture_on_commit_callbacks)
    assert len(_small_pilots(job, small)) == pilots_now
    assert UnrealMeasurement.objects.filter(worker=small).count() == pilots_now


@pytest.mark.parametrize('paused, changed_ago, pilots_now', [(True, OLD, 0), (False, 60, 0), (False, 3610, 1)],
                         ids=['paused-never-runs-out', 'resumed-60-s-ago', 'resumed-3610-s-ago'])
def test_the_pause_stops_the_wait_clock(waiting, paused, changed_ago, pilots_now, django_capture_on_commit_callbacks):
    """UP-5 step 4, PP-1: no timeout while paused; after a resume the wait counts from ``pause_changed_at``."""
    job, _lead, lead_record, small, small_client = waiting
    set_clock(lead_record, OLD)
    Project.objects.filter(pk=job.asset.project_id).update(
        is_paused=paused, pause_changed_at=timezone.now() - timedelta(seconds=changed_ago))
    heartbeat(small_client, small, django_capture_on_commit_callbacks)
    assert len(_small_pilots(job, small)) == pilots_now


@pytest.mark.parametrize('lifted_ago, pilots_now', [(60, 0), (3610, 1)], ids=['60-s-ago', '3610-s-ago'])
def test_the_clock_starts_again_when_a_held_version_goes_on(waiting, lifted_ago, pilots_now,
                                                            django_capture_on_commit_callbacks):
    """#785: the lead's test could not run while its version was on hold, so the wait counts from the lift."""
    job, _lead, lead_record, small, small_client = waiting
    set_clock(lead_record, OLD)
    Asset.objects.filter(pk=job.asset_id).update(
        card_hold_lifted_at=timezone.now() - timedelta(seconds=lifted_ago))
    heartbeat(small_client, small, django_capture_on_commit_callbacks)
    assert len(_small_pilots(job, small)) == pilots_now


def test_a_waiting_pair_takes_no_lock_and_writes_nothing(waiting, mocker, django_capture_on_commit_callbacks):
    """UP-5 (no lock for a pair that only waits), UP-13: the sweep reads, takes no lock, creates nothing."""
    job, _lead, _lead_record, small, small_client = waiting
    spies = (mocker.patch.object(machine_sweep, 'lock_project', wraps=machine_sweep.lock_project),
             mocker.patch.object(machine_sweep, 'lock_workers', wraps=machine_sweep.lock_workers))
    before = (UnrealMeasurement.objects.count(), len(pilot_workers(job.asset)))
    for _beat in range(2):
        sql = sweep_sql(small_client, small, django_capture_on_commit_callbacks)
        assert not [query for query in sql if 'FOR UPDATE' in query], sql
    assert [spy.call_count for spy in spies] == [0, 0]
    assert (UnrealMeasurement.objects.count(), len(pilot_workers(job.asset))) == before


def test_a_rendering_lead_pilot_is_still_waited_for(waiting, django_capture_on_commit_callbacks):
    """UP-5 step 4: the lead's pilot RENDERING (not only QUEUED) keeps the pair waiting."""
    job, lead, _lead_record, small, small_client = waiting
    [pilot] = pilots(job.asset)
    Job.objects.filter(pk=pilot.pk).update(status='RENDERING')
    heartbeat(small_client, small, django_capture_on_commit_callbacks)
    assert _small_pilots(job, small) == [] and pilot_workers(job.asset) == [lead.pk]
