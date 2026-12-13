# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Token management actions for workers (revoke, force re-enroll).

Extracted from heartbeat.py to keep file sizes under the 300-line limit.

Every action here is admin-only (issue #220).  The host viewset's
``HeartbeatViewSetPermission`` lets any authenticated caller through for
non-``list`` actions so that worker tokens can heartbeat, and the
viewset must not override ``get_permissions`` (AC-21a, see
``tests/integration/manager/test_enroll_rotation.py``), so the
restriction is set per action via ``@action(permission_classes=...)``,
which DRF applies in place of the viewset-level list for that action.
Every action logs which user performed it.
"""

import logging

from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.decorators import action
from rest_framework.response import Response

from ..models import Worker
from ..permissions import IsAdminSession
from ..services.row_locks import lock_own_rows
from .worker_lookup import worker_not_found, worker_pk_for

logger = logging.getLogger(__name__)

# Staff with a session (CSRF checked), and never a worker account or a DRF Token.
# A worker (or a non-staff user) must never be able to revoke, rotate or read
# any worker's credentials, its own included (WM-ADM-1).
ADMIN_ONLY = [IsAdminSession]


class WorkerTokenActionsMixin:
    """Mixin providing admin-only token actions for WorkerHeartbeatViewSet."""

    @staticmethod
    def _delete_tokens_locked(worker_uuid):
        """Delete the worker user's tokens under the Worker row lock; return ``(worker, error)``.

        The uuid is resolved to the pk once (WM-NM-1).  The row is locked
        before its tokens go, so a re-enrollment holding the same row lock
        (WM-ID-3) either finishes first (its new token is deleted too) or
        waits and then finds no token: a revoke is never lost (Worker row,
        then Token, as in enrollment).
        """
        pk = worker_pk_for(worker_uuid)
        with transaction.atomic():
            worker = lock_own_rows(Worker.objects).filter(pk=pk).first() if pk is not None else None
            if worker is None:
                return None, worker_not_found()
            if worker.user_id is None:
                return None, Response(
                    {"detail": "Worker has no linked user."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            Token.objects.filter(user_id=worker.user_id).delete()
        return worker, None

    @extend_schema(tags=['Management UI'])
    @action(
        detail=True, methods=['post'], url_path='revoke_token',
        permission_classes=ADMIN_ONLY,
    )
    def revoke_token(self, request, uuid=None):
        """Delete the DRF Token associated with a worker's User."""
        worker, err = self._delete_tokens_locked(uuid)
        if err:
            return err
        logger.info(
            "Token revoked for worker %s by user id=%s",
            worker.name, request.user.pk,
        )
        return Response({"detail": "Token revoked."})

    @extend_schema(tags=['Management UI'])
    @action(
        detail=True, methods=['post'], url_path='force_reenroll',
        permission_classes=ADMIN_ONLY,
    )
    def force_reenroll(self, request, uuid=None):
        """Revoke token so the worker re-enrolls on next heartbeat."""
        worker, err = self._delete_tokens_locked(uuid)
        if err:
            return err
        logger.info(
            "Forced re-enrollment for worker %s by user id=%s",
            worker.name, request.user.pk,
        )
        return Response({"detail": "Token revoked. Worker will re-enroll."})
