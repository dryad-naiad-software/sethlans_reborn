# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One benchmark result of one device of a worker (BM-12).

The worker renders a fixed Cycles scene once per device (the CPU and each
Blender card) and reports the time of its second frame; a CPU's is
scaled to the samples a card renders.  The manager keeps the latest row
per ``(worker, device_key)``; a row is *current* only while its device and
the worker's compute settings still match it (BM-17,
``services/farm_speeds``).
"""

from django.db import models
from django.utils import timezone

from .workers import Worker


class BenchmarkStatus(models.TextChoices):
    """Whether the run passed (``done``) or not (``failed``); a failed device takes no Blender job (BM-10)."""

    DONE = 'done', 'Done'
    FAILED = 'failed', 'Failed'


class DeviceBenchmark(models.Model):
    """The latest benchmark of ``device_key`` (``cpu`` or a card key) on ``worker``."""

    worker = models.ForeignKey(Worker, on_delete=models.CASCADE, related_name='benchmarks')
    device_key = models.CharField(max_length=64)
    identity = models.CharField(max_length=255, help_text="The card kind, or the CPU name, the run measured.")
    settings_sig = models.CharField(max_length=64, help_text="The worker's compute settings signature at the run.")
    backend = models.CharField(max_length=16, help_text="CPU, or the card's Cycles backend. Recorded only.")
    status = models.CharField(max_length=8, choices=BenchmarkStatus.choices)
    seconds = models.FloatField(null=True, blank=True, help_text="Frame time in seconds, a CPU's scaled to a card's samples.")
    threads = models.PositiveSmallIntegerField(null=True, blank=True, help_text="CPU threads of the run (cpu only).")
    blender_version = models.CharField(max_length=16)
    error = models.CharField(max_length=500, blank=True, default='')
    measured_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['worker', 'device_key'], name='devicebenchmark_worker_device_uniq'),
            models.CheckConstraint(
                condition=(models.Q(status=BenchmarkStatus.DONE, seconds__isnull=False)
                           | models.Q(status=BenchmarkStatus.FAILED, seconds__isnull=True)),
                name='devicebenchmark_seconds_by_status',
            ),
        ]

    def __str__(self):
        return f"{self.device_key} on worker {self.worker_id}: {self.status}"
