# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Offline and back-online alerts (worker management WM-AL-1..3).

One place builds the fixed message text and the web-app link, so the watch
and the heartbeat raise identical alerts.  Both run these inside the
transaction that changed ``Worker.offline_since``.
"""

from ..constants_worker import NotificationKind
from ..models import Notification

_MESSAGES = {
    NotificationKind.WORKER_OFFLINE: "{name} has gone offline",
    NotificationKind.WORKER_ONLINE: "{name} is back online",
}


def raise_worker_alert(kind, worker_pk, name, uuid):
    """Create the alert of ``kind`` for the worker; the name is copied into it (WM-AL-1)."""
    return Notification.objects.create(
        kind=kind, message=_MESSAGES[kind].format(name=name), worker_name=name,
        link=f'/workers/{uuid}', worker_id=worker_pk,
    )
