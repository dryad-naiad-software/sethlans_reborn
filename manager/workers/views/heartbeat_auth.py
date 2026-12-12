# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Caller binding for ``POST /api/heartbeat/`` (issue #215).

A heartbeat (or full re-registration) may only touch the ``Worker`` row
that belongs to the authenticated caller.  The worker is identified by
the token's user (``request.user.worker_profile``), never by the
``hostname`` in the request body.  The hostname is only information
(worker management WM-NM-2): it must be well formed (400 before any
write) and the heartbeat stores it; it no longer has to match the row.

New workers are created exclusively by ``POST /api/enroll/`` (or the
in-process ``services.auto_enroll`` path), which creates the ``User``,
``Token`` and ``Worker`` row together.  The heartbeat endpoint never
creates any of them.

A renamed machine simply reports its new hostname.
"""

import logging
from collections.abc import Mapping

from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.response import Response

from ..permissions import IsWorker
from ..serializers_enrollment import HOSTNAME_RE
from .heartbeat_worker_state import row_removed_response

logger = logging.getLogger(__name__)

NOT_A_WORKER_DETAIL = (
    "Heartbeat requires a worker API token. Enroll this worker via "
    "POST /api/enroll/ first."
)
BAD_HOSTNAME_DETAIL = "Hostname is missing or not valid."


def _forbidden(detail):
    """Return a 403 Response with *detail*."""
    return Response({"detail": detail}, status=status.HTTP_403_FORBIDDEN)


def bind_heartbeat_caller(request, view):
    """Resolve the caller's own ``Worker`` for a heartbeat request.

    Returns ``(worker, None)`` on success or ``(None, Response)`` when
    the request must be rejected:

    * 401 if the caller's token no longer exists (the worker was removed meanwhile);
    * 403 if the caller is not a token-authenticated worker user (an
      admin or dashboard session, or a token whose user has no linked
      ``Worker``);
    * 400 if the body is not a JSON object or its ``hostname`` is missing
      or breaks ``HOSTNAME_RE``.
    """
    if (
        isinstance(request.auth, Token) and not hasattr(request.user, 'worker_profile')
        and not Token.objects.filter(key=request.auth.key).exists()
    ):
        # Remove deleted the row, its user and the token while this request was in flight (WM-GATE-4).
        return None, row_removed_response()
    if not IsWorker().has_permission(request, view):
        logger.warning(
            "Heartbeat rejected: caller user id=%s is not a "
            "token-authenticated worker.",
            getattr(request.user, 'pk', None),
        )
        return None, _forbidden(NOT_A_WORKER_DETAIL)

    if not isinstance(request.data, Mapping):
        return None, Response(
            {"detail": "Expected a JSON object."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    worker = request.user.worker_profile
    hostname = request.data.get('hostname')
    if not isinstance(hostname, str) or HOSTNAME_RE.fullmatch(hostname) is None:
        return None, Response(
            {"detail": BAD_HOSTNAME_DETAIL},
            status=status.HTTP_400_BAD_REQUEST,
        )

    return worker, None
