# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: what a render does to a reference-derived record
(UP-9, RT-3).

Covers, through the real claim, ``memory-report/`` and worker ERROR
paths: the first driver is adopted with no staling; a ``self`` spill marks
only the derived record and leaves its reference ``fits``; ``spilled``
null after a render launch makes the record ``no_spill_check`` and the
next sweep gives the pair a pilot of its own, not another derived record,
while a report without a launch changes nothing; a machine failure of the
piece sets ``job_failed`` (with or without an accepted report, and then a
pilot), a project failure leaves the record alone.
"""

import pytest

from workers.models import UnrealMeasurement

from .job_retry_helpers import patch_error
from .machine_test_helpers import heartbeat, locked_ensure, render_job
from .machine_verdict_helpers import state_of
from .memory_report_helpers import accepted, post_report, report_body, self_spill
from .smart_pilot_helpers import LEAD_MB, SMALL_MB, derived_of, lead_fits, machine
from .unreal_helpers import unreal_asset
from .unreal_pilot_helpers import DRIVER, claim, pilots

pytestmark = pytest.mark.django_db


@pytest.fixture
def run(make_worker_client):
    """A derived record of a lead's result, its job claimed by the derived machine, and a second QUEUED job of the key."""
    asset = unreal_asset()
    job = render_job(asset)
    lead, _lead_client = machine(make_worker_client, 'sp-lead', LEAD_MB)
    small, client = machine(make_worker_client, 'sp-small', SMALL_MB)
    reference = lead_fits(asset, job.unreal_target_sha256, lead)
    assert locked_ensure(asset) == []
    derived = derived_of(asset, job.unreal_target_sha256, small)
    assert claim(client, job, small).status_code == 200
    render_job(asset, name='MtSecond')
    return job, reference, derived, small, client


def _row(record):
    return UnrealMeasurement.objects.values('verdict', 'verdict_source', 'stale_reason', 'driver_version',
                                            'current').get(pk=record.pk)


def test_the_first_driver_is_adopted_without_staling(run):
    """UP-9: a derived record with no driver stores the reported one and stays ``fits``."""
    job, reference, derived, _small, client = run
    assert derived.driver_version == ''
    accepted(client, job, report_body(derived, driver_version=DRIVER))
    assert _row(derived) == {'verdict': 'fits', 'verdict_source': 'reference', 'stale_reason': '',
                             'driver_version': DRIVER, 'current': True}


def test_a_self_spill_marks_only_the_derived_record(run):
    """UP-9: the spill turns the derived record ``does_not_fit``; its reference stays ``fits``."""
    job, reference, derived, _small, client = run
    accepted(client, job, self_spill(derived, driver_version=DRIVER), result='does_not_fit')
    assert _row(derived)['verdict'] == 'does_not_fit'
    assert _row(reference)['verdict'] == 'fits' and _row(reference)['stale_reason'] == ''


def test_no_spill_check_after_a_launch_leads_to_a_pilot_of_its_own(run, django_capture_on_commit_callbacks):
    """UP-9, UP-5 step 2: ``spilled`` null after a launch is ``retest_due``; the sweep pilots."""
    job, reference, derived, small, client = run
    accepted(client, job, report_body(derived, driver_version=DRIVER, spilled=None, render_launched=True),
             result='retest_due')
    assert _row(derived)['stale_reason'] == 'no_spill_check'
    assert state_of(derived) == 'retest_due'
    heartbeat(client, small, django_capture_on_commit_callbacks)
    current = derived_of(job.asset, job.unreal_target_sha256, small)
    assert current.pk != derived.pk and current.verdict_source == '' and current.pilot_job.target_worker_id == small.pk
    assert not UnrealMeasurement.objects.filter(worker=small, verdict_source='reference', current=True).exists()
    assert _row(reference)['stale_reason'] == ''


def test_a_report_without_a_launch_changes_nothing(run):
    """UP-9: ``spilled`` null with ``render_launched`` false (the warm-up's report) never stales."""
    job, _reference, derived, _small, client = run
    accepted(client, job, report_body(derived, spilled=None, shared_peak_mb=None, render_launched=False))
    assert _row(derived) == {'verdict': 'fits', 'verdict_source': 'reference', 'stale_reason': '',
                             'driver_version': '', 'current': True}


@pytest.mark.parametrize('reported', [True, False], ids=['report-named-it', 'no-report'])
def test_a_machine_failure_stales_the_derived_record_and_the_pair_pilots(
        run, reported, django_capture_on_commit_callbacks):
    """RT-3, RT-12: a machine failure sets ``job_failed``; the next sweep makes a pilot."""
    job, reference, derived, small, client = run
    if reported:
        accepted(client, job, report_body(derived, driver_version=DRIVER))
    assert patch_error(client, job, 'device lost', failure_kind='machine').status_code == 200
    assert _row(derived)['stale_reason'] == 'job_failed' and _row(derived)['verdict'] == 'fits'
    assert state_of(derived) == 'retest_due'
    heartbeat(client, small, django_capture_on_commit_callbacks)
    current = derived_of(job.asset, job.unreal_target_sha256, small)
    assert current.pk != derived.pk and current.verdict_source == '' and current.pilot_job is not None
    assert [p.target_worker_id for p in pilots(job.asset) if p.target_worker_id == small.pk] == [small.pk]


def test_a_project_failure_leaves_the_derived_record_alone(run):
    """RT-3, RT-12: a project error is not a machine's; the record keeps its state."""
    job, _reference, derived, _small, client = run
    before = _row(derived)
    resp = patch_error(client, job, 'asset missing', failure_kind='project')
    assert resp.status_code == 200, resp.data
    assert _row(derived) == before == {'verdict': 'fits', 'verdict_source': 'reference', 'stale_reason': '',
                                       'driver_version': '', 'current': True}


@pytest.mark.parametrize('figures', [
    {'spilled': False}, {'spilled': None, 'spill_cause': 'contention'}, {'spilled': None, 'shared_peak_mb': 96},
], ids=['spilled-false', 'spill-cause', 'shared-peak'])
def test_a_spill_figure_without_a_render_launch_is_refused(run, figures):
    """UP-9: a report with ``render_launched`` false carries no spill figure; 400 and nothing changes."""
    job, _reference, derived, _small, client = run
    before = _row(derived)
    body = report_body(derived, render_launched=False, **{'shared_peak_mb': None, 'spill_cause': None, **figures})
    resp = post_report(client, job, body)
    assert resp.status_code == 400 and 'render_launched' in resp.data, resp.data
    assert _row(derived) == before
