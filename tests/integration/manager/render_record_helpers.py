# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Not a test module.  Running tries and their records for the render history tests (#885)."""

from datetime import timedelta

from django.utils import timezone

from workers.models import Job, JobStatus, RenderRecord

CARD = {'kind': 'gpu', 'cards': [{'key': 'pci:0000:03:00.0', 'card_kind': None, 'name': 'Radeon RX 7900 XT'}]}
JOBS = '/api/jobs/'


def running(jobs, worker, generation=3):
    """Put ``jobs`` (a queryset) in the state of a try that ``worker`` claimed a minute ago; returns its start."""
    started = timezone.now() - timedelta(seconds=60)
    jobs.update(status=JobStatus.RENDERING, assigned_worker=worker, started_at=started, claim_device=CARD,
                claim_generation=generation)
    return started


def results():
    """``[(job pk, claim, result, machine, seconds)]`` of every record."""
    return list(RenderRecord.objects.order_by('job_id', 'claim_generation').values_list(
        'job_id', 'claim_generation', 'result', 'worker_name', 'seconds'))


def status_of(job):
    return Job.objects.values_list('status', flat=True).filter(pk=job.pk).first()
