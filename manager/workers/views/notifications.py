# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``/api/notifications/``: the admins' alerts (worker management WM-AL-4).

Session auth only, with CSRF (``IsAdminNotWorker``; a token of any kind is
refused: 401).  ``GET`` lists newest first, 50 a page; ``GET unread-count/``;
``POST <id>/acknowledge/``, ``POST acknowledge-all/``, ``DELETE <id>/`` and
``POST clear-all/`` (bodyless).  The watch is the only pruning writer.
"""

from django.utils import timezone
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response

from ..models import Notification
from ..permissions import IsAdminNotWorker
from ..serializers.notifications import (
    AcknowledgedCountResponse, DeletedCountResponse, NotificationSerializer, UnreadCountResponse,
)
from ..serializers.worker_card_schemas import DetailResponse
from ..session_auth import BrowserSessionAuthentication

_TAGS = ['Notifications']
_ERRORS = {403: DetailResponse}


class NotificationPagination(PageNumberPagination):
    """50 alerts a page."""

    page_size = 50


@extend_schema_view(
    list=extend_schema(tags=_TAGS, responses={200: NotificationSerializer(many=True), **_ERRORS}),
    destroy=extend_schema(tags=_TAGS, responses={204: None, **_ERRORS, 404: DetailResponse}),
)
class NotificationViewSet(mixins.ListModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """The alerts of the worker watch and the heartbeat."""

    authentication_classes = [BrowserSessionAuthentication]
    permission_classes = [IsAdminNotWorker]
    serializer_class = NotificationSerializer
    pagination_class = NotificationPagination
    queryset = Notification.objects.select_related('worker').order_by('-created_at', '-id')

    @extend_schema(tags=_TAGS, responses={200: UnreadCountResponse, **_ERRORS})
    @action(detail=False, methods=['get'], url_path='unread-count')
    def unread_count(self, request):
        """How many alerts nobody acknowledged yet."""
        return Response({'count': Notification.objects.filter(acknowledged_at__isnull=True).count()})

    @extend_schema(
        tags=_TAGS, request=None, responses={200: NotificationSerializer, **_ERRORS, 404: DetailResponse},
    )
    @action(detail=True, methods=['post'])
    def acknowledge(self, request, pk=None):
        """Mark one alert as read; an acknowledged one keeps its first time."""
        notification = self.get_object()
        Notification.objects.filter(pk=notification.pk, acknowledged_at__isnull=True).update(
            acknowledged_at=timezone.now())
        notification = Notification.objects.select_related('worker').filter(pk=notification.pk).first()
        if notification is None:  # cleared or pruned in between
            raise NotFound()
        return Response(self.get_serializer(notification).data)

    @extend_schema(tags=_TAGS, request=None, responses={200: AcknowledgedCountResponse, **_ERRORS})
    @action(detail=False, methods=['post'], url_path='acknowledge-all')
    def acknowledge_all(self, request):
        """Mark every unread alert as read."""
        count = Notification.objects.filter(acknowledged_at__isnull=True).update(acknowledged_at=timezone.now())
        return Response({'acknowledged': count})

    @extend_schema(tags=_TAGS, request=None, responses={200: DeletedCountResponse, **_ERRORS})
    @action(detail=False, methods=['post'], url_path='clear-all')
    def clear_all(self, request):
        """Delete every alert."""
        deleted = Notification.objects.all().delete()[0]
        return Response({'deleted': deleted})
