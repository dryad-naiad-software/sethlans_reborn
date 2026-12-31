# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The render history as a table (#885): what survives a delete, how long it stays, and that it locks nothing."""

import re
from datetime import timedelta
from unittest import mock

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from tests.row_lock_sql import captured_sql
from workers.models import Asset, Job, Project, RecordResult, RenderRecord, Worker
from workers.services import render_records, worker_watch, worker_watch_cleanup as cleanup

from .accounts.helpers import make_project, make_user
from .delete_lock_helpers import WRITE, row_locks
from .job_retry_helpers import blender_job
from .render_record_helpers import results, running

pytestmark = pytest.mark.django_db


def _records(count, ended_at):
    RenderRecord.objects.bulk_create([
        RenderRecord(project_name='P', render_name=f'r{n}', piece_kind='image', renderer='BLENDER', result='done',
                     claim_generation=1, started_at=ended_at, ended_at=ended_at + timedelta(seconds=n))
        for n in range(count)])


def test_the_history_outlives_its_rows(worker_with_token, admin_client):
    """#885: job, project and machine deleted: the names stay, and a filter over the project leaves the row out."""
    worker, _client = worker_with_token
    owner = make_user('ann')
    project = make_project(owner)
    job = blender_job(Asset.objects.create(project=project, name='AnnScene'), name='Still')
    running(Job.objects.filter(pk=job.pk), worker)
    render_records.record_exits(job.pk, RecordResult.FAILED)
    Job.objects.filter(pk=job.pk).update(status='ERROR')
    kept, mine = results(), RenderRecord.objects.filter(project__owner=owner)
    assert admin_client.delete(f'/api/users/{owner.pk}/').status_code == 200
    assert not mine.exists() and RenderRecord.objects.filter(project__owner=Project.objects.get().owner).count() == 1
    assert admin_client.delete(f'/api/projects/{project.pk}/').status_code == 204
    assert admin_client.delete(f'/api/heartbeat/{worker.uuid}/').status_code == 204
    assert not (Job.objects.exists() or Project.objects.exists() or Worker.objects.exists())
    assert results() == kept
    [record] = RenderRecord.objects.select_related('project', 'job', 'worker')
    assert (record.project, record.job, record.worker) == (None, None, None)
    assert (record.project_name, record.render_name) == ('AnnProject', 'Still')
    assert not RenderRecord.objects.filter(project__isnull=False, project__owner__isnull=False).exists()


def test_a_record_locks_no_other_row(asset, worker_with_token):
    """#885: Job rows are locked by the caller; a lock on the project or machine here would be the wrong order."""
    job = blender_job(asset)
    running(Job.objects.filter(pk=job.pk), worker_with_token[0])
    with row_locks(), CaptureQueriesContext(connection) as ctx:
        render_records.record_exits(job.pk, RecordResult.DONE)
    sqls = captured_sql(ctx)
    assert not [sql for sql in sqls if 'FOR UPDATE' in sql]
    [write] = [sql for sql in sqls if WRITE.match(sql)]  # each database has its own words for "ignore a second one"
    assert re.match(r'INSERT (OR IGNORE |IGNORE )?INTO "workers_renderrecord"', write), write
    with connection.cursor() as cursor:
        found = connection.introspection.get_constraints(cursor, 'workers_renderrecord').values()
    assert not [row for row in found if row['foreign_key']]


def test_old_records_go_in_small_steps():
    """#885: 90 days, the oldest first, at most one batch in each tick of the watch; the newer ones stay."""
    now = timezone.now()
    _records(5, now - timedelta(days=91))
    _records(1, now - timedelta(days=89))
    with mock.patch.object(cleanup, 'RECORDS_PER_TICK', 3):
        with CaptureQueriesContext(connection) as ctx:
            assert cleanup.prune_render_records(now) == 3
        assert list(RenderRecord.objects.order_by('pk').values_list('render_name', flat=True)) == ['r3', 'r4', 'r0']
        assert not [sql for sql in captured_sql(ctx) if WRITE.match(sql) and 'LIMIT' in sql]
        worker_watch.run_once(now)
    assert RenderRecord.objects.count() == 1
