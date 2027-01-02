# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker management enums (worker management WM-ST-1, WM-ST-5, WM-AL-1).

Each class is the one choices object its model field and its serializer
field use; ``ENUM_NAME_OVERRIDES`` (``sethlans_manager/drf_config.py``) pins
the OpenAPI names to them.
"""

from django.db import models


class WorkerApproval(models.TextChoices):
    """Whether an admin accepted the worker (``Worker.approval``)."""
    PENDING = 'pending', 'Waiting for approval'
    ACCEPTED = 'accepted', 'Accepted'


class WorkerHold(models.TextChoices):
    """Why a worker does not take jobs, as it reports it (``Worker.hold``)."""
    PAUSED = 'paused', 'Paused'
    OUTSIDE_HOURS = 'outside_hours', 'Outside its hours'
    IN_USE = 'in_use', 'In use'


class WorkerShownStatus(models.TextChoices):
    """The status the manager shows, first match wins (WM-ST-5)."""
    PENDING = 'PENDING', 'Waiting for approval'
    DISABLED = 'DISABLED', 'Disabled'
    OFFLINE = 'OFFLINE', 'Offline'
    PAUSED = 'PAUSED', 'Paused'
    OUTSIDE_HOURS = 'OUTSIDE_HOURS', 'Outside its hours'
    IN_USE = 'IN_USE', 'In use'
    RENDERING = 'RENDERING', 'Rendering'
    IDLE = 'IDLE', 'Idle'


class WorkerNameRequestResult(models.TextChoices):
    """The answer to a worker's name request (WM-NM-6)."""
    APPLIED = 'applied', 'Applied'
    STALE = 'stale', 'Stale'
    TAKEN = 'taken', 'Taken'
    INVALID = 'invalid', 'Invalid'


class NotificationKind(models.TextChoices):
    """The kinds of alert (``Notification.kind``)."""
    WORKER_OFFLINE = 'worker_offline', 'Worker went offline'
    WORKER_ONLINE = 'worker_online', 'Worker is back online'
    WORKER_PENDING = 'worker_pending', 'Worker waiting for approval'
    WORKER_RENAMED = 'worker_renamed', 'Worker renamed itself'
    USER_PENDING = 'user_pending', 'Account waiting for approval'
    DISK_LOW = 'disk_low', 'Disk nearly full'
    CERTIFICATE_CHANGED = 'certificate_changed', 'Certificate replaced'
    SIGN_IN_GUESSING = 'sign_in_guessing', 'Many wrong codes at sign-in'


# The take-back messages of Disable and Remove (WM-ADM-3, WM-ADM-4).
TAKEN_BACK_DISABLED = "Taken back: the machine was turned off for Sethlans."
TAKEN_BACK_REMOVED = "Taken back: the machine was removed."


class DeviceUnknown(models.TextChoices):
    """Why it cannot be said on which graphics card or processor a started job renders (#881)."""
    NOT_KNOWN = 'not_known', 'Not known'
    NOT_RECORDED = 'not_recorded', 'Not recorded'
