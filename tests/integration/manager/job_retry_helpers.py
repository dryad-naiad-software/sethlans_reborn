# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared helpers for the retry-on-another-machine tests (RT-1 to RT-12).  Not a test module."""

from datetime import timedelta

from django.utils import timezone

from workers.models import Job, JobFailure, Worker

from .unreal_pilot_helpers import claim

JOBS = '/api/jobs/'
POLL = {'status': 'QUEUED', 'assigned_worker__isnull': 'true', 'available_versions': '4.2.19'}


def blender_worker(make_worker_client, hostname, *, seen_ago=0, hold=None, **fields):
    """A token-authed accepted worker with Blender 4.2.19; ``(worker, client)``.

    ``seen_ago`` seconds since its last heartbeat and ``hold`` are written with ``update()``
    (``last_seen`` is ``auto_now``).
    """
    worker, client, _token = make_worker_client(hostname)
    values = {'available_tools': {'blender': ['4.2.19']}, 'last_seen': timezone.now() - timedelta(seconds=seen_ago),
              'hold': hold, **fields}
    Worker.objects.filter(pk=worker.pk).update(**values)
    worker.refresh_from_db()
    return worker, client


def blender_job(asset, name='RetryFrame', **extra):
    """A QUEUED Blender job (ORM)."""
    return Job.objects.create(name=name, asset=asset, output_file_pattern='//render/f_####.png', **extra)


def patch_error(client, job, error='boom', **extra):
    """A worker's ERROR report; the response."""
    body = {'status': 'ERROR', 'error_message': error, 'last_output': f'log of {error}', **extra}
    return client.patch(f'{JOBS}{job.pk}/', body, format='json')


def fail_on(worker, client, job, error='boom', **extra):
    """``worker`` claims ``job`` and reports ERROR; the PATCH response."""
    resp = claim(client, job, worker)
    assert resp.status_code == 200, resp.data
    resp = patch_error(client, job, error, **extra)
    assert resp.status_code == 200, resp.data
    return resp


def state(job):
    """``(status, assigned worker pk)`` of the stored job."""
    return tuple(Job.objects.values_list('status', 'assigned_worker').get(pk=job.pk))


def failure_rows(job):
    """``[(worker name, kind)]`` of the job's failure rows, oldest first."""
    rows = JobFailure.objects.filter(job=job).order_by('failed_at', 'pk')
    return list(rows.values_list('worker_name', 'kind'))


def error_of(job):
    return Job.objects.values_list('error_message', flat=True).get(pk=job.pk)
