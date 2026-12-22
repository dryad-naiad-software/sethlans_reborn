# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Serializers of ``/api/notifications/`` (worker management WM-AL-1, WM-AL-4).

``worker_name``, ``user_name`` and ``previous_name`` are their own fields: the web app
builds each alert line from ``kind`` with the names as separate elements and
never from ``message`` as one string.
"""

from drf_spectacular.utils import inline_serializer
from rest_framework import serializers

from ..models import Notification


class NotificationSerializer(serializers.ModelSerializer):
    """One alert; the worker is named by its uuid when it still exists."""

    worker_uuid = serializers.UUIDField(source='worker.uuid', read_only=True, allow_null=True, default=None)
    acknowledged = serializers.SerializerMethodField()

    class Meta:
        model = Notification
        fields = [
            'id', 'kind', 'message', 'worker_name', 'user_name', 'previous_name', 'link', 'worker_uuid',
            'created_at', 'acknowledged_at', 'acknowledged',
        ]
        read_only_fields = fields

    def get_acknowledged(self, obj) -> bool:
        return obj.acknowledged_at is not None


UnreadCountResponse = inline_serializer('NotificationUnreadCount', {'count': serializers.IntegerField()})
AcknowledgedCountResponse = inline_serializer('NotificationAcknowledgedCount', {'acknowledged': serializers.IntegerField()})
DeletedCountResponse = inline_serializer('NotificationDeletedCount', {'deleted': serializers.IntegerField()})
