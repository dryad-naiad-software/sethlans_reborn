# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Canceling a disabled worker's queued memory tests at once (worker
management WM-ST-3).

``machine_test_cancel`` cancels a project's QUEUED targeted pilots whose
worker is no longer eligible, "This machine is turned off for Sethlans." for a disabled one,
even while it is offline.  The sweep and the triggers call it per project;
:func:`cancel_pilots_of` is the Disable action calling it for every project
that has such a pilot, one transaction per project in the sweep's lock order
(``lock_project``, the pilots' Job rows, ``lock_workers``, the records).
Enable lets the sweep make the tests again.
"""

import logging

from django.db import DatabaseError, transaction

from ..constants import UnrealKind
from ..models import Job, JobStatus, Project
from .machine_test_cancel import cancel_ineligible_pilots, release_records
from .unreal_pilot import lock_project
from .worker_locks import lock_workers

logger = logging.getLogger(__name__)


def _project_pks(worker):
    return sorted(set(Job.objects.filter(
        target_worker=worker, unreal_kind=UnrealKind.PILOT, status=JobStatus.QUEUED,
    ).values_list('asset__project_id', flat=True)))


def cancel_pilots_of(worker):
    """Cancel the QUEUED targeted pilots of the (just disabled) ``worker``; return how many were canceled.

    A failure in one project is logged and the others still run: the next
    sweep or trigger cancels what is left.
    """
    total = 0
    for project_pk in _project_pks(worker):
        try:
            with transaction.atomic():
                try:
                    project = lock_project(Project(pk=project_pk))
                except Project.DoesNotExist:
                    continue
                canceled = cancel_ineligible_pilots(project)  # Job rows (SKIP LOCKED) before the Worker rows
                if canceled:
                    lock_workers()
                    release_records(canceled)
                total += len(canceled)
        except DatabaseError:
            logger.warning(
                "Canceling the memory tests of disabled worker %s in project %s failed; the sweep retries.",
                worker.name, project_pk, exc_info=True,
            )
    return total
