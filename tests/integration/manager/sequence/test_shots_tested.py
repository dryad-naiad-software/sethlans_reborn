# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: a memory test result says how many of its shots the test saw (#841).

Covers: a version of 800 shots (256 tested, in the record, the machine
row and the version's warning); one whose shots were all tested; a later
version of tested shots only takes that result over and says "all
tested", one with a shot the test did not see gets its own test; a result
taken from another machine's test has that test's numbers; a job without
shots has none.
"""

import pytest

from workers.models import Project, UnrealMeasurement

from ..machine_rows_helpers import keyed_job, machines, row_of
from ..machine_test_helpers import locked_ensure, render_job
from ..smart_pilot_helpers import LEAD_MB, SMALL_MB, derived_of, lead_fits, machine
from ..unreal_helpers import unreal_asset
from ..unreal_pilot_helpers import KIND, measure, pilots, record_of
from .submission_helpers import SUBMISSIONS, done_discovery, small_shots_body, submit

pytestmark = pytest.mark.django_db

MANY = 800
# A gap before the last shot: its lead-in reaches no other shot.
LAST = 2 * MANY + 10
LONG_EDIT = small_shots_body(
    playback_range=[0, LAST + 2],
    shots=[[f'sh{n:04}', 2 * n, 2 * n + 2] for n in range(MANY - 1)] + [[f'sh{MANY - 1:04}', LAST, LAST + 2]])


@pytest.fixture
def asset(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    asset = unreal_asset()
    # The least lead-in, and no sound (see _submit): few other shots are reached.
    Project.objects.filter(pk=asset.project_id).update(unreal_lead_in_ms=0)
    return asset


def _submit(admin_client, asset, **overrides):
    return submit(admin_client, asset, sound=False, **overrides)[0]


def _detail(admin_client, submission):
    return admin_client.get(f'{SUBMISSIONS}{submission.pk}/').data


def _shots(row):
    return row['state'], row['shots_tested'], row['shots_total']


def _counts(record):
    return record.shots_tested, record.shots_total


def _result_of(submission, worker):
    return UnrealMeasurement.objects.get(target_sha256=submission.piece_target_sha256, worker=worker, current=True)


@pytest.mark.parametrize(('body', 'tested', 'total'), [(LONG_EDIT, 256, MANY), (None, 3, 3)], ids=['800', 'all'])
def test_a_version_says_how_many_shots_were_tested(admin_client, asset, worker_with_token, body, tested, total):
    worker, client = worker_with_token
    done_discovery(admin_client, asset, worker, client, body=body)
    submission = _submit(admin_client, asset)
    [pilot] = pilots(asset)
    record = record_of(pilot)
    assert _counts(record) == (tested, total)
    assert _shots(_detail(admin_client, submission)['machines'][0]) == ('testing', None, None)
    measure(record)
    detail = _detail(admin_client, submission)
    assert _shots(detail['machines'][0]) == ('fits', tested, total)
    assert any(f'measured {tested} of {total} shots' in text for text in detail['warnings']) is (tested < total)


def test_only_tested_shots_are_taken_over(admin_client, asset, worker_with_token):
    """The sampled test saw the first and the last shot, not the second."""
    worker, client = worker_with_token
    done_discovery(admin_client, asset, worker, client, body=LONG_EDIT)
    _submit(admin_client, asset)
    measure(record_of(pilots(asset)[0]))
    tested = _submit(admin_client, asset, shots=['sh0000', 'sh0799'])
    assert len(pilots(asset)) == 1
    derived = _result_of(tested, worker)
    assert (derived.verdict_source, *_counts(derived)) == ('covered', 2, 2)
    assert _shots(_detail(admin_client, tested)['machines'][0]) == ('fits', 2, 2)
    partly = _submit(admin_client, asset, shots=['sh0000', 'sh0001'])
    own = _result_of(partly, worker)
    assert len(pilots(asset)) == 2 and own.pilot_job_id == pilots(asset)[1].pk
    assert _counts(own) == (2, 2)


def test_a_result_from_another_machine_has_that_tests_numbers(admin_client, make_worker_client):
    job = render_job(unreal_asset())
    lead, _client = machine(make_worker_client, 'shots-lead', LEAD_MB)
    small, _client = machine(make_worker_client, 'shots-small', SMALL_MB)
    lead_fits(job.asset, job.unreal_target_sha256, lead, peak=5000, shots_total=MANY, shots_tested=256)
    locked_ensure(job.asset)
    assert derived_of(job.asset, job.unreal_target_sha256, small).verdict_source == 'reference'
    assert _shots(row_of(machines(admin_client, job), small)) == ('fits', 256, MANY)


def test_a_job_without_shots_has_no_numbers(admin_client, make_worker_client):
    job = keyed_job()
    worker, _client = machine(make_worker_client, 'shots-none', LEAD_MB, KIND)
    [pilot] = locked_ensure(job.asset)
    measure(record_of(pilot))
    assert _shots(row_of(machines(admin_client, job), worker)) == ('fits', None, None)
