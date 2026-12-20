# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared helpers of the queue lock and requeue tests (issues #252, #413, #422).  Not a test module."""

import re

import pytest
from django.core.files.base import ContentFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from tests.row_lock_sql import captured_sql
from workers.models import Animation, Job, JobStatus

from .job_retry_helpers import blender_job
from .machine_test_helpers import emulated_row_locks

ANIMATIONS = '/api/animations/'
STORAGE = Job._meta.get_field('output_file').storage


def stored_files(job, thumbnail=True, **fields):
    """Store a real output file (and thumbnail) for ``job`` and point the row at them; the storage names."""
    names = {'output_file': STORAGE.save(f'outputs/{job.pk}.png', ContentFile(b'out'))}
    if thumbnail:
        names['thumbnail'] = STORAGE.save(f'thumbnails/{job.pk}.png', ContentFile(b'thumb'))
    Job.objects.filter(pk=job.pk).update(**names, **fields)
    job.refresh_from_db()
    return names


def make_animation(admin_client, asset, name='QueueLocksAnim'):
    resp = admin_client.post(ANIMATIONS, {
        'name': name, 'project': str(asset.project.pk), 'asset_id': asset.pk,
        'output_file_pattern': '//render/f_####.png', 'start_frame': 1, 'end_frame': 3, 'frame_step': 1,
    }, format='json')
    assert resp.status_code == 201, resp.data
    return Animation.objects.get(name=name)


def rendering_job(asset, name='QueueLocksJob'):
    job = blender_job(asset, name)
    Job.objects.filter(pk=job.pk).update(status=JobStatus.RENDERING, started_at=timezone.now())
    job.refresh_from_db()
    return job


def statements(call):
    """``(result, [sql])`` of ``call()`` under emulated row locks."""
    with emulated_row_locks(), CaptureQueriesContext(connection) as ctx:
        result = call()
    return result, captured_sql(ctx)


def job_write(sqls):
    """Index of the first real write to the Job table (not the zero-row SQLite write lock)."""
    return next(i for i, sql in enumerate(sqls)
                if sql.startswith('UPDATE "workers_job"') and '__write_lock__' not in sql)


def lock_index(sqls, table):
    return next(i for i, sql in enumerate(sqls) if 'FOR UPDATE' in sql and f'FROM "{table}"' in sql)


BY_PK = r'ORDER BY (1|"workers_job"\."id") ASC'


@pytest.fixture(autouse=True)
def media_root(settings, tmp_path):
    """Real files, in a scratch folder (imported by the test modules)."""
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


def ids_per_statement(sqls):
    """The largest number of ids in one ``IN (...)`` list of the Job updates and failure-row deletes."""
    sizes = [0]
    for sql in sqls:
        if sql.startswith(('UPDATE "workers_job"', 'DELETE FROM "workers_jobfailure"')) and '__write_lock__' not in sql:
            sizes += [len(m.split(',')) for m in re.findall(r'IN \(([^()]*)\)', sql)]
    return max(sizes)
