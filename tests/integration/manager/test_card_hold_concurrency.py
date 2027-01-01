# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration test: two machines report a stopped graphics card at the same moment, and the version is held (#785).

Real threads and real commits, on a file SQLite database or the server database the suite runs on.  Both failure
rows are committed before either check starts, and both checks start together.
"""

import threading

import pytest
from django.db import connection, connections
from django.test.utils import CaptureQueriesContext

from workers.models import ManagerSettings
from workers.services import card_hold

from .card_hold_helpers import HUNG, is_held, ready_machine
from .job_retry_helpers import patch_error
from .machine_test_helpers import emulated_row_locks, render_job
from .sqlite_file_db import file_backed_sqlite
from .unreal_helpers import unreal_asset
from .unreal_pilot_helpers import claim, fits_record


@pytest.fixture
def two_running(transactional_db, tmp_path, make_worker_client):
    """``(version, [(job, client), (job, client)])``: each on its own machine."""
    # A transactional test's flush may have removed the row the migration made.
    ManagerSettings.objects.get_or_create(pk=1, defaults={'manager_id': 'm', 'enrollment_key': 'k'})
    with file_backed_sqlite(tmp_path):
        version, running = unreal_asset(), []
        for name in ('hold-one', 'hold-two'):
            worker, client = ready_machine(make_worker_client, name)
            job = render_job(version, name)
            fits_record(version, job.unreal_target_sha256, worker)
            assert claim(client, job, worker).status_code == 200
            running.append((job, client))
        yield version, running


def test_two_reports_at_once(two_running, monkeypatch):
    """#785: exactly one of the two checks sets the hold."""
    version, running = two_running
    together, real = threading.Barrier(2, timeout=20), card_hold.check
    results, errors = [], []

    def check(asset_id):
        together.wait()
        results.append(real(asset_id))

    def report(job, client):
        try:
            assert patch_error(client, job, HUNG, failure_kind='card_fault').status_code == 200
        except Exception as exc:  # reported by the test, so no thread dies silently
            errors.append(exc)
        finally:
            connections.close_all()

    monkeypatch.setattr(card_hold, 'check', check)
    threads = [threading.Thread(target=report, args=each, daemon=True) for each in running]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert not errors and not any(thread.is_alive() for thread in threads), errors
    assert sorted(results) == [False, True] and is_held(version)


@pytest.mark.django_db
def test_the_check_locks_the_version_and_nothing_else():
    """#785: no new step in the lock order."""
    version = unreal_asset()
    with emulated_row_locks(), CaptureQueriesContext(connection) as queries:
        card_hold.check(version.pk)
    locked = [query['sql'] for query in queries if 'FOR UPDATE' in query['sql']]
    assert len(locked) == 1 and 'FROM "workers_asset"' in locked[0].replace('`', '"')
