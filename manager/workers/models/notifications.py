# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``Notification``: an alert for the admins (worker management WM-AL-1).

Written by the worker watch, the heartbeat, enrollment and the server start; read through
``/api/notifications/``.  Admin-only for now (user scope comes with H1).
The caps and the pruning belong to the watch, the single pruning writer.
"""

from django.conf import settings
from django.db import models

from ..constants_worker import NotificationKind
from .workers import Worker


class Notification(models.Model):
    """One alert; the worker's name is copied so it survives a Remove."""

    kind = models.CharField(max_length=20, choices=NotificationKind.choices)
    message = models.TextField(
        help_text="Fixed text with the worker's name; kept for email later.",
    )
    worker_name = models.CharField(max_length=63, blank=True, default='')
    user_name = models.CharField(
        max_length=150, blank=True, default='',
        help_text="The username of a user_pending alert; copied so it survives a delete (UR-WEB-5).",
    )
    previous_name = models.CharField(
        max_length=63, null=True, blank=True,
        help_text="The old name, for a worker_renamed alert.",
    )
    link = models.CharField(
        max_length=255, blank=True, default='',
        help_text="A server-built web-app path starting with one '/'.",
    )
    worker = models.ForeignKey(
        Worker, null=True, blank=True, on_delete=models.SET_NULL, related_name='notifications',
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True, db_index=True)

    def __str__(self):
        return self.message
