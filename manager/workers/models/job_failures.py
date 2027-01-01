# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One failed attempt of a job on one machine (RT-2).

A job that fails is retried on another machine (``services/job_retry``);
each failure leaves a row here, so the job is never offered to the same
machine again (RT-4), is shown with who failed it (RT-9) and ends in ERROR
after ``MAX_RETRIES`` failures.  A manual requeue deletes the rows (RT-7).
"""

from django.db import models
from django.db.models import Q
from django.utils import timezone

from ..constants import UnrealKind
from .jobs import Job
from .workers import Worker

MAX_ERROR_LENGTH = 1000


class FailureKind(models.TextChoices):
    """What the worker says failed (RT-12): the machine (retried) or the project (not retried, Unreal only).

    ``refused`` (Unreal only): the machine cannot do this work at all, so it gave the job back without trying.
    It is never a counted try (``services/job_refusal``).  ``card_full`` (Unreal renders only): the render filled
    the graphics card's memory and waits for a new memory test, not counted either (#788).  ``card_fault`` (Unreal
    renders, sound and memory tests): the graphics card stopped answering and the machine refuses the project for it;
    a counted try like ``machine``, and what ``services/card_hold`` counts (#785).
    """

    MACHINE = 'machine', 'Machine'
    PROJECT = 'project', 'Project'
    REFUSED = 'refused', 'Refused'
    CARD_FULL = 'card_full', 'Graphics card full'
    CARD_FAULT = 'card_fault', 'Graphics card stopped answering'


# The kinds that are never a counted try.
UNCOUNTED = (FailureKind.REFUSED, FailureKind.CARD_FULL)
# The rows that count as a failed try.
COUNTED_TRY = ~Q(kind__in=UNCOUNTED)
# The rows that keep their machine away from the job.  A ``render`` job that was refused or filled the card is only
# marked: the memory test of its machine says whether that machine can take it.
KEEPS_AWAY = ~Q(kind__in=UNCOUNTED, job__unreal_kind=UnrealKind.RENDER)


class JobFailure(models.Model):
    """A failure of ``job`` on ``worker``; ``worker_name`` outlives a removed worker."""

    job = models.ForeignKey(Job, on_delete=models.CASCADE, related_name='failures', db_index=False)
    worker = models.ForeignKey(Worker, on_delete=models.SET_NULL, null=True, blank=True, related_name='job_failures')
    worker_name = models.CharField(max_length=63, help_text="The worker's name when the job failed on it.")
    kind = models.CharField(max_length=16, choices=FailureKind.choices, default=FailureKind.MACHINE)
    error = models.TextField(blank=True, default='', help_text="The first 1,000 characters of the error.")
    failed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        indexes = [models.Index(fields=['job', 'worker'], name='jobfailure_job_worker_idx')]

    def __str__(self):
        return f"{self.job_id} failed on {self.worker_name}"
