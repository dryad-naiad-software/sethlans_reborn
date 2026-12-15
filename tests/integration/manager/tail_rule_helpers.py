# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared builders for the tail rule tests (TL-1..TL-6).  Not a test module."""

from datetime import timedelta

from django.utils import timezone

from workers.models import Animation, Job, JobStatus, TiledJob, Worker

from tests.unit.manager.card_report_helpers import KEY
from .benchmark_helpers import prepare, seed

JOBS = '/api/jobs/'
POLL = {'status': 'QUEUED', 'assigned_worker__isnull': 'true', 'available_versions': '4.2.19'}
FAST, SLOW = 2.0, 6.0


def worker(make_worker_client, name, seconds, *, hold=None, online=True, method='gpu', cards=None):
    """An accepted worker with a prepared card report and a ``done`` row of ``seconds`` for ``KEY``."""
    made, client, _token = make_worker_client(name)
    prepare(made, method=method, cards=cards)
    last_seen = timezone.now() - (timedelta(seconds=5) if online else timedelta(days=1))
    Worker.objects.filter(pk=made.pk).update(last_seen=last_seen, hold=hold)
    made.refresh_from_db()
    if seconds is not None:
        seed(made, KEY, seconds=seconds)
    return made, client


def group(project, asset, kind, *, queued=2, last_start_age=60, avg_done=100, engine='CYCLES', label='Tail',
          started=True, **job_fields):
    """A group of one DONE job (started ``last_start_age`` s ago) and ``queued`` QUEUED ones; returns the queued jobs.

    With ``started=False`` there is no DONE job and the queued ones were queued ``last_start_age`` s ago.
    """
    if kind == 'animation':
        owner = {'animation': Animation.objects.create(
            project=project, asset=asset, name=f'{label}Anim', output_file_pattern='//r/f_####.png',
            start_frame=1, end_frame=queued + 1)}
    elif kind == 'tiled':
        owner = {'tiled_job': TiledJob.objects.create(
            project=project, asset=asset, name=f'{label}Tiled', final_resolution_x=64, final_resolution_y=64)}
    else:
        owner = {}
    base = {'asset': asset, 'output_file_pattern': '//r/f_####.png', 'render_engine': engine, **owner, **job_fields}
    if owner and started:
        Job.objects.create(name=f'{label}Done', status=JobStatus.DONE, render_time_seconds=avg_done,
                           started_at=timezone.now() - timedelta(seconds=last_start_age), **base)
    jobs = [Job.objects.create(name=f'{label}Queued{index}', **base) for index in range(queued)]
    if not started:  # nothing has started: the window runs from when the jobs were queued
        Job.objects.filter(pk__in=[job.pk for job in jobs]).update(
            queued_at=timezone.now() - timedelta(seconds=last_start_age))
    return jobs


def offered(client, free_devices=KEY):
    """The ids of the jobs a poll with ``free_devices`` offers (``None`` leaves the parameter out)."""
    params = dict(POLL) if free_devices is None else {**POLL, 'free_devices': free_devices}
    resp = client.get(JOBS, params)
    assert resp.status_code == 200, resp.data
    return {row['id'] for row in resp.data}
