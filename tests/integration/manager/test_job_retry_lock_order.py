# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: the lock order of the retry paths, read from the statements (RT-3, RT-4, RT-6).

Row locks are emulated as in the other ``*_lock_sql`` tests (the clause is kept as a comment), so the order
shows on any database: Project, then Job rows, then Worker rows, then the failure row or the submission.
"""

import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from tests.row_lock_sql import captured_sql

from workers.models import JobFailure
from workers.services import retry_sweep

from .fits_nowhere_helpers import dnf_record
from .job_retry_helpers import blender_job, blender_worker, fail_on, patch_error
from .machine_test_helpers import emulated_row_locks, render_job
from .sequence.build_helpers import version
from .unreal_helpers import unreal_asset
from .unreal_pilot_helpers import claim, fits_record, ready_worker

pytestmark = pytest.mark.django_db
_FROM = re.compile(r'\bFROM "(workers_\w+)"')
_INSERT = re.compile(r'^\s*INSERT INTO "(workers_\w+)"')
JOB, WORKER, PROJECT = 'workers_job', 'workers_worker', 'workers_project'
SUBMISSION, FAILURE = 'workers_sequencesubmission', 'workers_jobfailure'


def _trace(sql):
    """``['lock:<table>', 'insert:<table>', 'read:workers_jobfailure']`` in statement order."""
    events = []
    for query in sql:
        if 'FOR UPDATE' in query:
            events.append(f'lock:{_FROM.search(query).group(1)}')
        elif _INSERT.match(query):
            events.append(f'insert:{_INSERT.match(query).group(1)}')
        elif query.startswith('SELECT') and f'FROM "{FAILURE}"' in query:
            events.append(f'read:{FAILURE}')
    return events


def _captured(call):
    with emulated_row_locks(), CaptureQueriesContext(connection) as ctx:
        result = call()
    return result, _trace(captured_sql(ctx))


def _first(events, event):
    return events.index(event)


@pytest.fixture
def unreal_farm(worker_with_token, make_worker_client):
    """Unreal asset; A claims a piece it fits; B fits it too."""
    asset = unreal_asset()
    a, a_client = worker_with_token
    ready_worker(a)
    b, _b_client, _token = make_worker_client('rt-lock-b')
    ready_worker(b)
    piece = render_job(asset)
    for each in (a, b):
        fits_record(asset, piece.unreal_target_sha256, each)
    assert claim(a_client, piece, a).status_code == 200
    return asset, piece, a, a_client, b


def test_an_unreal_machine_failure_locks_the_job_then_the_workers_then_writes_the_row(unreal_farm):
    """RT-3: Job, Workers, then the ``JobFailure`` insert."""
    _asset, piece, _a, a_client, _b = unreal_farm
    resp, events = _captured(lambda: patch_error(a_client, piece, 'crash', failure_kind='machine'))
    assert resp.status_code == 200
    assert _first(events, f'lock:{JOB}') < _first(events, f'lock:{WORKER}') < _first(events, f'insert:{FAILURE}')


def test_an_unreal_project_failure_locks_no_worker(unreal_farm):
    """RT-3, RT-12: the project branch writes the row without any Worker lock."""
    _asset, piece, _a, a_client, _b = unreal_farm
    resp, events = _captured(lambda: patch_error(a_client, piece, 'crash', failure_kind='project'))
    assert resp.status_code == 200
    assert f'insert:{FAILURE}' in events and f'lock:{WORKER}' not in events


def test_a_blender_failure_locks_no_worker(make_worker_client, asset):
    """RT-3: Blender takes no Worker lock either."""
    a, a_client = blender_worker(make_worker_client, 'rt-a')
    blender_worker(make_worker_client, 'rt-b')
    job = blender_job(asset)
    assert claim(a_client, job, a).status_code == 200
    _resp, events = _captured(lambda: patch_error(a_client, job, 'boom'))
    assert f'insert:{FAILURE}' in events and f'lock:{WORKER}' not in events


def test_a_claim_reads_the_failure_rows_after_the_job_lock(make_worker_client, asset):
    """RT-4: the refusal reads ``JobFailure`` under the job's row lock, so a retry being written cannot slip past."""
    a, a_client = blender_worker(make_worker_client, 'rt-a')
    blender_worker(make_worker_client, 'rt-b')
    job = blender_job(asset)
    fail_on(a, a_client, job)
    resp, events = _captured(lambda: claim(a_client, job, a))
    assert resp.status_code == 409
    assert _first(events, f'lock:{JOB}') < _first(events, f'read:{FAILURE}')


def test_the_retry_stop_locks_project_jobs_workers_then_the_submission(
        admin_client, settings, tmp_path, worker_with_token, make_worker_client):
    """RT-6 step 3: Project, Job rows (ascending), Worker rows, then the version's refresh."""
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    asset = unreal_asset()
    a, a_client = worker_with_token
    submission = version(admin_client, asset, a, a_client, sound=False)
    b, _b_client, _token = make_worker_client('rt-lock-b')
    ready_worker(b)
    piece = submission.jobs.filter(unreal_kind='render').order_by('pk').first()
    dnf_record(asset, piece.unreal_target_sha256, b)
    JobFailure.objects.create(job=piece, worker=a, worker_name=a.name, error='crash')
    stopped, events = _captured(lambda: retry_sweep.stop_project(asset.project_id, [piece.pk]))
    assert stopped == 1
    locks = [event for event in events if event.startswith('lock:')]
    assert locks == [f'lock:{PROJECT}', f'lock:{JOB}', f'lock:{WORKER}', f'lock:{SUBMISSION}'], events
