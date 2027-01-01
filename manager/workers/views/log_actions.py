# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The logs of the farm, for admins with a session (#895).

``manager-log/`` reads the manager's own log.  ``heartbeat/{uuid}/log/``
asks a machine for its log (POST) and gives what it sent (GET);
``heartbeat/log/`` takes the machine's answer (``services/worker_logs.py``).
"""

import logging

from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, OpenApiTypes, extend_schema
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from sethlans_manager.logging_config import LOGGING
from sethlans_manager.parsers import FiniteJSONParser
from shared.log_tail import read_log

from ..models import Worker
from ..permissions import IsAdminSession, IsWorker
from ..refusals import Refusal
from ..serializers.logs import LogAnswerSerializer, LogAskedSerializer, MachineLogSerializer, ManagerLogSerializer
from ..serializers.worker_card_schemas import DetailResponse
from ..services import worker_logs
from .worker_lookup import worker_not_found, worker_pk_for

logger = logging.getLogger(__name__)

NO_STORE = 'private, no-store'
# With SETHLANS_LOG_SQL=1 it logs every query with its values, session keys among them: never on the page.
SQL_LOGGER = 'django.db.backends'
_RETRY_AFTER = OpenApiParameter(
    'Retry-After', OpenApiTypes.INT, OpenApiParameter.HEADER, response=[429],
    description='Seconds until it may be asked again.')


def manager_log_path():
    """The file the manager logs to."""
    return LOGGING['handlers']['file']['filename']


class ManagerLogView(APIView):
    """``GET manager-log/``."""

    permission_classes = [IsAdminSession]

    @extend_schema(tags=['Management UI'], responses={
        200: ManagerLogSerializer, 403: DetailResponse,
        503: OpenApiResponse(description='{"code": "log_unreadable", "detail": "..."}')})
    def get(self, request):
        """The newest lines of the manager's log, with passwords, keys and personal folder names masked.

        Database queries, which the manager logs only when told to, are left out.
        """
        try:
            lines, cut = read_log(manager_log_path(), without=SQL_LOGGER)
        except OSError:
            logger.warning("The manager's own log could not be read.", exc_info=True)
            raise Refusal(503, 'log_unreadable', "The manager's log cannot be read just now.") from None
        return Response(ManagerLogSerializer({'read_at': timezone.now(), 'cut': cut, 'lines': lines}).data)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response['Cache-Control'] = NO_STORE
        return response


class WorkerLogActionsMixin:
    """The log actions of WorkerHeartbeatViewSet."""

    def finalize_response(self, request, response, *args, **kwargs):
        """No answer about a log is stored on the way, a refusal included."""
        response = super().finalize_response(request, response, *args, **kwargs)
        if getattr(self, 'action', None) in ('log', 'log_answer'):
            response['Cache-Control'] = NO_STORE
        return response

    @extend_schema(operation_id='heartbeat_log_answer', tags=['Worker Agent'], request=LogAnswerSerializer, responses={
        204: None, 400: OpenApiTypes.OBJECT,
        409: OpenApiResponse(description='{"code": "log_request_closed", "detail": "..."}: the id is unknown, '
                                         'answered, replaced or too old. Do not send it again.')})
    @action(detail=False, methods=['post'], url_path='log', url_name='log-answer',
            permission_classes=[IsWorker], parser_classes=[FiniteJSONParser])
    def log_answer(self, request):
        """The caller's newest log lines, for the ``log_request`` of its heartbeat answer."""
        body = LogAnswerSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        sent = body.validated_data
        if not worker_logs.store(request.user.worker_profile.pk, sent['id'], sent['lines'], sent['cut']):
            raise Refusal(409, 'log_request_closed', "Nobody waits for this answer any more.")
        return Response(status=204)

    @extend_schema(methods=['GET'], tags=['Management UI'], responses={
        200: MachineLogSerializer, 403: DetailResponse, 404: DetailResponse})
    @extend_schema(methods=['POST'], tags=['Management UI'], request=None, parameters=[_RETRY_AFTER], responses={
        202: LogAskedSerializer, 403: DetailResponse, 404: DetailResponse,
        409: OpenApiResponse(description='{"code": "offline" or "too_old", "detail": "..."}'),
        429: OpenApiResponse(description='{"code": "asked_just_now", "detail": "..."}')})
    @action(detail=True, methods=['get', 'post'], url_path='log', permission_classes=[IsAdminSession])
    def log(self, request, uuid=None):
        """Ask a machine for its newest log lines (POST), or read the last ones it sent (GET).

        The machine answers after its next heartbeat; a second request joins the one that waits.
        """
        if request.method == 'POST':
            pk = worker_pk_for(uuid)
            asked_at = worker_logs.ask(pk, request.user.pk) if pk is not None else None
            if asked_at is None:
                return worker_not_found()
            return Response(LogAskedSerializer({'state': worker_logs.WAITING, 'requested_at': asked_at}).data, status=202)
        worker = Worker.objects.filter(uuid=uuid).only('pk', 'last_seen', 'can_send_log').first()
        if worker is None:
            return worker_not_found()
        return Response(MachineLogSerializer(worker_logs.read(worker, request.user.pk)).data)
