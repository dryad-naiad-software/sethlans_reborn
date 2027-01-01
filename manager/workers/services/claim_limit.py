# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
How many jobs one worker may hold at once.

The limit keeps one machine from taking the whole queue. It must never
stop a worker that does its work, so it is the most one can hold, and more:

* 17 jobs that run: one per graphics card (a worker uses at most 16) and one
  on the processor. An Unreal job, of any kind, takes the place of one of them.
* 17 jobs of the process before a restart, if putting them back in the queue
  failed and waits for the next heartbeats.
* A few finished jobs whose results still wait for the manager: their cards are
  free, so the next jobs run already.
* Claims whose answer was lost, until the heartbeats show that nobody runs
  them (a minute).

The number is fixed: cards are what the worker itself reports.
"""
from ..models import Job, JobStatus

MAX_HELD_JOBS = 50
TOO_MANY_JOBS_MESSAGE = f"This machine already has {MAX_HELD_JOBS} jobs."


def held_jobs_refusal(worker):
    """The 409 text when ``worker`` holds its limit of jobs, else ``None``.

    Called under the lock on the worker's row, which every claim of it takes, so
    claims sent together are counted one after the other.
    """
    held = Job.objects.filter(assigned_worker_id=worker.pk, status=JobStatus.RENDERING).count()
    return TOO_MANY_JOBS_MESSAGE if held >= MAX_HELD_JOBS else None
