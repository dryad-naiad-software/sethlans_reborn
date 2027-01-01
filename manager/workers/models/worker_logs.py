# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The newest log lines of one machine and the request for them (#895).

One row per machine, made at the first request.  It is written only while
the machine's Worker row is locked, except for the removal of an old copy
(``services/worker_logs.py``).  Not on the Worker itself, whose rows are
read far more often than a log.
"""

from django.db import models

from .workers import Worker


class WorkerLog(models.Model):
    """The last request for a machine's log, and the last copy it sent."""

    worker = models.OneToOneField(Worker, on_delete=models.CASCADE, related_name='log_copy')
    request_id = models.UUIDField(null=True, help_text="The request that waits for its answer; null once it came.")
    requested_at = models.DateTimeField(null=True, help_text="Of the last request, answered or not.")
    requested_by = models.PositiveBigIntegerField(
        null=True, help_text="The id of the user who asked last. No foreign key: the user may be gone.")
    received_at = models.DateTimeField(null=True, help_text="Null while there is no copy.")
    cut = models.BooleanField(default=False, help_text="Whether the machine left out older lines.")
    lines = models.JSONField(default=list, help_text="Masked, oldest first; see shared/log_lines.py.")

    def __str__(self):
        return f"Log of worker {self.worker_id}"
