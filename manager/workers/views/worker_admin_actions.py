# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Admin actions on a worker (worker management WM-ADM-1, WM-NM-7).

``POST /api/heartbeat/{uuid}/accept/``, ``disable/``, ``enable/`` and
``rename/`` answer 200 with the worker row (``WorkerSerializer``);
``DELETE /api/heartbeat/{uuid}/`` (Remove) answers 204 and a second one 404.
Session and CSRF only: a worker token gets 403 and a client token 401
(``IsAdminNotWorker``; ``destroy`` through ``ADMIN_ACTIONS``).  The writes
and their order are in ``services/worker_admin.py``.
"""

import logging
from collections.abc import Mapping

from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from ..serializers import WorkerSerializer
from ..serializers.worker_card_schemas import DetailResponse
from ..services import worker_admin
from ..services.worker_names import NAME_RULE_MESSAGE
from .token_actions import ADMIN_ONLY
from .worker_lookup import worker_not_found, worker_pk_for

logger = logging.getLogger(__name__)

_ERRORS = {code: DetailResponse for code in (401, 403, 404)}


class WorkerRenameRequest(serializers.Serializer):
    """Body of ``rename/`` (OpenAPI only; the rule is checked by hand for its message)."""

    name = serializers.CharField(max_length=63, help_text="The new name (WM-NM-3).")


def _row_response(worker):
    """The refreshed row as 200, or 404 when it is gone."""
    if worker is None:
        return worker_not_found()
    return Response(WorkerSerializer(worker, context={'now': timezone.now()}).data)


class WorkerAdminActionsMixin:
    """Accept, Disable, Enable, Rename and Remove for ``WorkerHeartbeatViewSet``."""

    @extend_schema(tags=['Management UI'], request=None, responses={200: WorkerSerializer, **_ERRORS})
    @action(detail=True, methods=['post'], permission_classes=ADMIN_ONLY)
    def accept(self, request, uuid=None):
        """Accept a worker waiting for approval (an accepted worker is unchanged)."""
        pk = worker_pk_for(uuid)
        if pk is None:
            return worker_not_found()
        worker = worker_admin.accept(pk, request.user)
        logger.info("Worker id=%s accepted by user id=%s", pk, request.user.pk)
        return _row_response(worker)

    @extend_schema(tags=['Management UI'], request=None, responses={200: WorkerSerializer, **_ERRORS})
    @action(detail=True, methods=['post'], permission_classes=ADMIN_ONLY)
    def disable(self, request, uuid=None):
        """Disable a worker: its running jobs go back to the queue and it claims nothing."""
        pk = worker_pk_for(uuid)
        if pk is None:
            return worker_not_found()
        worker = worker_admin.disable(pk, request.user)
        logger.info("Worker id=%s disabled by user id=%s", pk, request.user.pk)
        return _row_response(worker)

    @extend_schema(tags=['Management UI'], request=None, responses={200: WorkerSerializer, **_ERRORS})
    @action(detail=True, methods=['post'], permission_classes=ADMIN_ONLY)
    def enable(self, request, uuid=None):
        """Enable a disabled worker."""
        pk = worker_pk_for(uuid)
        if pk is None:
            return worker_not_found()
        worker = worker_admin.enable(pk)
        logger.info("Worker id=%s enabled by user id=%s", pk, request.user.pk)
        return _row_response(worker)

    @extend_schema(
        tags=['Management UI'], request=WorkerRenameRequest,
        responses={200: WorkerSerializer, 400: DetailResponse, 401: DetailResponse, 403: DetailResponse,
                   404: DetailResponse, 409: DetailResponse},
    )
    @action(detail=True, methods=['post'], permission_classes=ADMIN_ONLY, parser_classes=[JSONParser])
    def rename(self, request, uuid=None):
        """Rename a worker (the name rule, unique case-insensitively; no automatic suffix)."""
        data = request.data
        name = data.get('name') if isinstance(data, Mapping) else None
        pk = worker_pk_for(uuid)
        if pk is None:
            return worker_not_found()
        try:
            worker = worker_admin.rename(pk, name)
        except worker_admin.NameRefused as refused:
            code = status.HTTP_409_CONFLICT if refused.taken else status.HTTP_400_BAD_REQUEST
            return Response({"detail": refused.detail or NAME_RULE_MESSAGE}, status=code)
        return _row_response(worker)

    @extend_schema(tags=['Management UI'], request=None, responses={204: None, 409: DetailResponse, **_ERRORS})
    def destroy(self, request, uuid=None):
        """Remove a worker: its jobs go back to the queue, then it and its plain worker user are deleted."""
        pk = worker_pk_for(uuid)
        try:
            removed = pk is not None and worker_admin.remove(pk, request.user)
        except worker_admin.EnabledAgain as again:
            return Response({"detail": again.detail}, status=status.HTTP_409_CONFLICT)
        if not removed:
            return worker_not_found()
        logger.info("Worker id=%s removed by user id=%s", pk, request.user.pk)
        return Response(status=status.HTTP_204_NO_CONTENT)
