# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker heartbeat endpoint.

Heartbeats need a worker token and are bound to the caller's own row;
listing workers and the token actions are admin-only
(``IsAdminSession``, issue #220, WM-ADM-1).  All enrollment-key handling has been
removed from this file — new workers must hit ``POST /api/enroll/``
first to obtain a token (enrollment creates the ``User``, ``Token`` and
``Worker`` row), then call this endpoint on subsequent heartbeats.  A
heartbeat only ever acts on the caller's own ``Worker`` row and never
creates a worker, user or token (issue #215, see ``heartbeat_auth``).

See ``enroll.py`` for the enrollment flow and
``development/specs/worker-enrollment.md`` for the full rationale.
"""

import logging

from django.db import DatabaseError, transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, OpenApiTypes, extend_schema, extend_schema_view
from rest_framework import status, viewsets
from rest_framework.authentication import TokenAuthentication
from rest_framework.authtoken.models import Token
from rest_framework.response import Response

from ..constants_worker import WorkerApproval
from ..models import Worker
from ..permissions import HeartbeatViewSetPermission
from ..session_auth import BrowserSessionAuthentication
from ..serializers import WorkerAnswerSerializer, WorkerSerializer
from ..services.machine_tests import ensure_for_worker
# Module import, attributes read at call time: ``worker_reconcile`` imports
# ``views.stuck_jobs``, so a ``from`` import here would be an import cycle.
from ..services import worker_reconcile
from ..services.farm_speeds import farm_speeds
from ..services.blender_cache import runner as blender_cache_runner
from ..worker_states import online_q
from . import heartbeat_card_sync
from .benchmark_actions import WorkerBenchmarkActionsMixin
from .card_actions import WorkerCardActionsMixin
from .heartbeat_auth import bind_heartbeat_caller
from .heartbeat_benchmark import accepted_answer_fields
from .heartbeat_cards import apply_card_report
from .heartbeat_schema import WorkerHeartbeatResponseSerializer
from .heartbeat_worker_state import (
    WorkerRemoved, apply_name_request, apply_reported_state, bind_machine_id, clear_offline, row_removed_response,
    save_reported_fields,
)
from .heartbeat_unreal import (
    _validate_active_job_ids, _validate_boot_id, apply_unreal_heartbeat,
    apply_unreal_registration,
)
# Validators are re-exported below so tests that import them from this
# module (``from workers.views.heartbeat import _sanitize_cpu_name``)
# keep working after the split.
from .heartbeat_validators import (  # noqa: F401
    WORKER_ACCEPTED_STATUSES,
    _extract_gpu_name,
    _sanitize_cpu_name,
    _sanitize_os,
    _validate_available_tools,
    _validate_blender_platform,
    _validate_ip_address,
    _validate_ui_cert_fingerprint,
    _validate_ui_url,
    _validate_worker_status,
)
from .stuck_jobs import requeue_stuck_jobs
from .token_actions import WorkerTokenActionsMixin
from .worker_admin_actions import WorkerAdminActionsMixin
from .worker_lookup import WORKER_UUID_REGEX
from .yield_actions import WorkerYieldActionsMixin

logger = logging.getLogger(__name__)


def _answer(request, worker):
    """The heartbeat answer: the bound row, with the verify code from the caller's own token."""
    return WorkerAnswerSerializer(worker, context={'token_key': request.auth.key}).data


@extend_schema(parameters=[OpenApiParameter('uuid', OpenApiTypes.UUID, OpenApiParameter.PATH)])
@extend_schema_view(
    list=extend_schema(tags=['Worker Agent']),
    create=extend_schema(
        tags=['Worker Agent'],
        responses=WorkerHeartbeatResponseSerializer,
    ),
)
class WorkerHeartbeatViewSet(
    WorkerAdminActionsMixin,
    WorkerYieldActionsMixin,
    WorkerTokenActionsMixin,
    WorkerCardActionsMixin,
    WorkerBenchmarkActionsMixin,
    viewsets.ViewSet,
):
    """Worker heartbeats and admin token management.

    The enrollment key path has moved to ``POST /api/enroll/`` (spec
    FR-19).  Access is decided per action.  ``create`` requires a
    worker token and binds to the caller's own worker (issue #215, see
    ``heartbeat_auth``); ``yield-event`` checks worker ownership in its
    mixin; ``list`` and the admin token actions (revoke/force re-enroll)
    require ``IsAdminSession`` (issue #220, WM-ADM-1).  Every per-worker route
    takes the worker's ``uuid`` (WM-NM-1).
    """

    lookup_field = 'uuid'
    lookup_value_regex = WORKER_UUID_REGEX

    authentication_classes = [TokenAuthentication, BrowserSessionAuthentication]
    # ``list`` admin-only, other actions IsAuthenticated (issue #220).
    permission_classes = [HeartbeatViewSetPermission]

    # Back-compat shim: existing unit tests
    # (``tests/unit/manager/test_heartbeat_helpers.py``) call
    # ``WorkerHeartbeatViewSet._extract_gpu_name(...)`` directly.  The
    # implementation now lives in ``heartbeat_validators`` — this
    # staticmethod just delegates so the test surface stays stable.
    _extract_gpu_name = staticmethod(_extract_gpu_name)

    def list(self, request):
        """Lists all registered workers with has_token status."""
        token_exists = Token.objects.filter(
            user_id=OuterRef('user_id'),
        )
        workers = Worker.objects.select_related(
            'accepted_by', 'disabled_by', 'user__auth_token',
        ).prefetch_related('benchmarks').annotate(
            _has_token=Exists(token_exists),
        )
        now = timezone.now()
        serializer = WorkerSerializer(
            workers, many=True,
            context={'now': now, 'farm_speeds': farm_speeds(online_q(now, 'worker__'))},
        )
        return Response(serializer.data)

    def create(self, request):
        """Worker heartbeat or full re-registration of the caller's own row.

        Only token-authenticated worker users may call this; the
        target ``Worker`` is the caller's own (issue #215).  See
        ``heartbeat_auth.bind_heartbeat_caller``.
        """
        return self._process_heartbeat(request)

    def _process_heartbeat(self, request):
        """Bind the caller's worker and dispatch to registration or heartbeat."""
        worker, error = bind_heartbeat_caller(request, self)
        if error is not None:
            return error

        registering = 'os' in request.data
        handler = self._handle_full_registration if registering else self._handle_heartbeat
        try:
            mismatch = bind_machine_id(worker, request.data) if registering else None
            if mismatch is not None:
                return mismatch
            name_result = apply_name_request(worker, request.data)
            result = handler(request, worker)
        except WorkerRemoved:
            return row_removed_response()
        except worker_reconcile.ReconcileError:
            # The previous boot_id is restored: the worker's registration
            # retry repeats the reconciliation (FR-RT-12).
            return Response(
                {"error": "Worker restart reconciliation failed; retry registration."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        if name_result is not None:
            result['name_request_result'] = name_result
        result.update(heartbeat_card_sync.sync(worker, request.data))  # after the handler's save (D24)
        transaction.on_commit(lambda: ensure_for_worker(worker.pk, worker=worker), robust=True)  # memory tests D16
        result.update(accepted_answer_fields(worker))  # an accepted worker only (#496, BM-14)
        return Response(result, status=status.HTTP_200_OK)

    def _handle_full_registration(self, request, worker):
        """Refresh the caller's own Worker row with full system info.

        The row, its ``User`` and its ``Token`` were created by
        enrollment; this branch never creates or re-links any of them
        and never returns a token (the caller already holds its own).
        """
        first_registration = not worker.os
        available_tools = _validate_available_tools(
            request.data.get('available_tools', {}),
        )
        worker.ip_address = _validate_ip_address(
            request.data.get('ip_address'),
        )
        worker.os = _sanitize_os(request.data.get('os'))
        worker.available_tools = available_tools
        worker.last_seen = timezone.now()
        worker.ui_url = _validate_ui_url(request.data.get('ui_url'))
        worker.cpu_name = _sanitize_cpu_name(request.data.get('cpu_name', ''))
        worker.gpu_name = _extract_gpu_name(available_tools)
        worker.status = _validate_worker_status(
            request.data.get('status', 'IDLE'),
        )
        worker.ui_cert_fingerprint = _validate_ui_cert_fingerprint(
            request.data.get('ui_cert_fingerprint', ''),
        )
        old_platform = worker.blender_platform
        worker.blender_platform = _validate_blender_platform(request.data.get('blender_platform'))
        save_reported_fields(worker, [
            'ip_address', 'os', 'available_tools', 'last_seen',
            'ui_url', 'cpu_name', 'gpu_name', 'status',
            'ui_cert_fingerprint', 'blender_platform',
        ] + apply_reported_state(worker, request.data, registration=True)
            + apply_unreal_registration(worker, request.data) + apply_card_report(worker, request.data))
        clear_offline(worker)
        # The wanted builds count accepted workers only; Accept wakes the runner for a pending one (#497).
        if worker.blender_platform != old_platform and worker.approval == WorkerApproval.ACCEPTED:
            transaction.on_commit(blender_cache_runner.reconcile_and_wake, robust=True)
        boot_id = _validate_boot_id(request.data.get('worker_boot_id'))
        if boot_id is not None:
            worker_reconcile.reconcile_worker_restart(worker, boot_id)

        if first_registration:
            logger.info("Worker registration. Worker: %s", worker.name)
        else:
            logger.debug("Worker re-registration. Worker: %s", worker.name)
        return _answer(request, worker)

    def _handle_heartbeat(self, request, worker):
        """Update last_seen and reported state for the caller's worker."""
        worker.last_seen = timezone.now()
        worker.ui_url = _validate_ui_url(
            request.data.get('ui_url'),
        )
        raw_status = request.data.get('status', worker.status)
        worker.cpu_name = _sanitize_cpu_name(
            request.data.get('cpu_name', worker.cpu_name),
        )
        worker.status = _validate_worker_status(raw_status)
        worker.ui_cert_fingerprint = _validate_ui_cert_fingerprint(
            request.data.get('ui_cert_fingerprint', ''),
        )
        update_fields = [
            'last_seen', 'ui_url',
            'cpu_name', 'status', 'ui_cert_fingerprint',
        ]
        update_fields.extend(apply_reported_state(worker, request.data))
        if 'available_tools' in request.data:
            worker.available_tools = _validate_available_tools(
                request.data['available_tools'],
            )
            worker.gpu_name = _extract_gpu_name(worker.available_tools)
            update_fields.extend(['available_tools', 'gpu_name'])

        schedule_data = request.data.get('schedule')
        if schedule_data is not None:
            if isinstance(schedule_data, dict):
                recognized_keys = {
                    'enabled', 'days', 'start', 'end',
                    'timezone', 'overrides_idle_detection',
                }
                cleaned = {
                    k: v for k, v in schedule_data.items()
                    if k in recognized_keys
                }
                worker.schedule_config = cleaned
                update_fields.append('schedule_config')
            else:
                logger.warning(
                    "Ignoring non-dict schedule payload from "
                    "worker %s",
                    worker.name,
                )

        update_fields.extend(apply_unreal_heartbeat(worker, request.data))
        update_fields.extend(apply_card_report(worker, request.data))
        save_reported_fields(worker, update_fields)
        clear_offline(worker)
        logger.debug("Worker heartbeat. Worker: %s", worker.name)
        requeue_stuck_jobs()
        try:  # only for the process that registered last (#247)
            worker_reconcile.reconcile_heartbeat(
                worker, _validate_active_job_ids(request.data.get('active_job_ids')),
                _validate_boot_id(request.data.get('worker_boot_id')), now=worker.last_seen)
        except DatabaseError:
            logger.warning("Live reconciliation for %s failed; retried next heartbeat.",
                           worker.name, exc_info=True)
        return _answer(request, worker)
