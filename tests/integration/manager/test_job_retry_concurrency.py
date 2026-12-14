# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration test: a retry being written and a claim of the same job end with exactly one claim (RT-4, NF-1).

The repository has no PostgreSQL test database, so the race runs on a file SQLite database with real threads
(``sqlite_file_db.py``), as the other concurrency tests do.  The failure row, the retry and the claim's read of
that row all happen under the job's row lock; on SQLite the claim waits on the database write lock the retry
holds from its first statement.
"""

import threading

import pytest
from django.db import connections

from workers.models import Job, JobFailure
from workers.services import job_retry

from .job_retry_helpers import blender_job, blender_worker, patch_error, state
from .sqlite_file_db import file_backed_sqlite
from .unreal_pilot_helpers import claim

FAILED_HERE = "This job failed on this machine; it is retried on another one."


@pytest.fixture
def file_database(transactional_db, tmp_path):
    with file_backed_sqlite(tmp_path):
        yield


def _thread(results, errors, name, call):
    def target():
        try:
            results[name] = call()
        except Exception as exc:  # reported by the test, so no thread dies silently
            errors.append(exc)
        finally:
            connections.close_all()
    return threading.Thread(target=target, daemon=True)


def test_a_claim_during_a_retry_waits_and_one_machine_gets_the_job(file_database, make_worker_client, asset,
                                                                   monkeypatch):
    """RT-4: while A's failure is written the claims wait; then A is refused and B gets the job."""
    a, a_client = blender_worker(make_worker_client, 'rt-a')
    b, b_client = blender_worker(make_worker_client, 'rt-b')
    job = blender_job(asset)
    assert claim(a_client, job, a).status_code == 200
    entered, release = threading.Event(), threading.Event()
    real = job_retry.other_machine_exists

    def held(*args, **kwargs):
        found = real(*args, **kwargs)  # the failure row is already written
        entered.set()
        release.wait(10)
        return found

    monkeypatch.setattr(job_retry, 'other_machine_exists', held)
    results, errors = {}, []
    failing = _thread(results, errors, 'fail', lambda: patch_error(a_client, job, 'boom').status_code)
    claiming = _thread(results, errors, 'claim', lambda: claim(b_client, job, b).status_code)
    failing.start()
    try:
        assert entered.wait(10), errors
        claiming.start()
        claiming.join(0.5)
        assert claiming.is_alive() and 'claim' not in results, results
    finally:
        release.set()
        failing.join(30)
        if claiming.ident is not None:
            claiming.join(30)
    assert not failing.is_alive() and not claiming.is_alive()
    assert not errors, errors
    assert results == {'fail': 200, 'claim': 200}
    refused = claim(a_client, job, a)
    assert (refused.status_code, refused.data) == (409, {'error': FAILED_HERE})
    assert JobFailure.objects.filter(job=job, worker=a).count() == 1
    assert state(job) == ('RENDERING', b.pk)
    assert Job.objects.filter(status='RENDERING').count() == 1
