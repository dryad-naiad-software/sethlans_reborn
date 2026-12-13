# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The "waiting for approval" alert raised at enrollment (worker management WM-ENR-5).

A new pending row, or an existing row sent back to pending, raises
"<name> is waiting for approval" with a link to the worker's page.  At most
one unacknowledged alert of this kind exists per worker, so a worker that
enrolls again while its alert is open raises no second one.  Call it inside
the enrollment transaction, under the Worker row lock.
"""

from ..constants_worker import NotificationKind
from ..models import Notification


def raise_waiting_for_approval(worker):
    """Record the alert unless this worker already has an open one; return whether it did."""
    if Notification.objects.filter(
        worker=worker, kind=NotificationKind.WORKER_PENDING, acknowledged_at__isnull=True,
    ).exists():
        return False
    Notification.objects.create(
        kind=NotificationKind.WORKER_PENDING,
        message=f'{worker.name} is waiting for approval',
        worker_name=worker.name,
        link=f'/workers/{worker.uuid}',
        worker=worker,
    )
    return True
