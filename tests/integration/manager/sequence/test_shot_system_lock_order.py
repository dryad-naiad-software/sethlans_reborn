# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: the lock order of the paths of #751, read from the statements (UL-MGR-2, UL-MGR-3, UL-PIC-4).

Row locks are emulated as in ``test_job_retry_lock_order.py``, so the order shows on any database: Project, Job
rows, Worker rows, memory results, the version.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from tests.row_lock_sql import captured_sql
from workers.services import shot_system_sweep

from ..job_retry_helpers import patch_error
from ..machine_test_helpers import emulated_row_locks
from ..unreal_helpers import unreal_asset
from ..unreal_pilot_helpers import claim
from .submission_helpers import pieces_of
from .system_helpers import LINUX, WINDOWS, done, fits, on_system, split_pieces, split_version, take, unseen

pytestmark = pytest.mark.django_db
PROJECT, JOB, WORKER = 'workers_project', 'workers_job', 'workers_worker'
RECORD, SUBMISSION = 'workers_unrealmeasurement', 'workers_sequencesubmission'
TABLES = (PROJECT, JOB, WORKER, RECORD, SUBMISSION)


def _locks(call):
    """``(result, the tables in the order they are first locked)``."""
    with emulated_row_locks(), CaptureQueriesContext(connection) as ctx:
        result = call()
    order = []
    for sql in captured_sql(ctx):
        table = next((name for name in TABLES if f'FROM "{name}"' in sql), None) if 'FOR UPDATE' in sql else None
        if table and table not in order:
            order.append(table)
    return result, order


@pytest.fixture
def farm(admin_client, settings, tmp_path, worker_with_token, make_worker_client, monkeypatch):
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    monkeypatch.setattr(shot_system_sweep, 'watch_started_at', lambda: None)
    win, win_client = worker_with_token
    submission = split_version(admin_client, unreal_asset(), win, win_client)
    lin, _client, _token = make_worker_client('order-linux')
    on_system(win, WINDOWS)
    on_system(lin, LINUX)
    fits(submission, win, lin)
    return submission, win, win_client, lin


def test_a_claim_of_a_split_piece(farm):
    """#751, UL-MGR-2: Job, the own Worker row, then the version."""
    submission, win, client, _lin = farm
    resp, order = _locks(lambda: claim(client, split_pieces(submission)[0], win))
    assert resp.status_code == 200 and order == [JOB, WORKER, SUBMISSION]


def test_opening_a_shot(farm):
    """#751, UL-MGR-3."""
    submission, _win, _client, lin = farm
    done(split_pieces(submission)[0], LINUX)
    unseen(lin, 11)
    opened, order = _locks(lambda: shot_system_sweep.open_shot(submission.asset.project_id, submission.pk, 1))
    assert opened == 2 and order == [PROJECT, JOB, WORKER, SUBMISSION]


def test_opening_a_shot_locks_its_pieces_by_primary_key(farm):
    """#751: a lock through the index that holds ``status`` could deadlock with a claim or a result (InnoDB)."""
    submission, _win, _client, lin = farm
    done(split_pieces(submission)[0], LINUX)
    unseen(lin, 11)
    with emulated_row_locks(), CaptureQueriesContext(connection) as ctx:
        assert shot_system_sweep.open_shot(submission.asset.project_id, submission.pk, 1) == 2
    [lock] = [sql for sql in captured_sql(ctx) if 'FOR UPDATE' in sql and f'FROM "{JOB}"' in sql]
    where = lock.split(' WHERE ', 1)[1]
    assert '"id" IN' in where and 'unreal_split_shot' not in where and 'status' not in where


def test_a_refused_render(farm):
    """#751, UL-PIC-4: Job, Workers, the machine's results; the version's refresh is last."""
    submission, win, client, _lin = farm
    piece = take(client, pieces_of(submission)[-1], win)
    resp, order = _locks(lambda: patch_error(client, piece, 'no ray tracing', failure_kind='refused'))
    assert resp.status_code == 200 and order == [JOB, WORKER, RECORD, SUBMISSION]
