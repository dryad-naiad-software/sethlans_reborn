# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Post-setup manager summary endpoint (``GET /api/manager/summary/``).

Returns the same payload that the old ``setup_summary_view`` served
during the wizard, but from the admin side of the house so enrolled
admins can re-fetch the enrollment key / fingerprint after setup
completes.  Admin session only (``IsAdminSession``, WM-KEY-2; the key is a secret, a DRF Token gets 403);
the key is sent in its display form and the answer is never cached.
"""

from __future__ import annotations

import logging

from drf_spectacular.utils import extend_schema
from ..worker_token_auth import WorkerTokenAuthentication
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.response import Response

from sethlans_manager import runtime_state
from sethlans_manager.bind_config import get_manager_bind
from shared.public_host import parse_address

from .. import enrollment_key
from ..permissions import IsAdminSession
from ..session_auth import BrowserSessionAuthentication
from ..serializers.worker_card_schemas import DetailResponse
from .auth_schema import ManagerSummaryResponse

logger = logging.getLogger(__name__)


def _url_host(host: str) -> str:
    """The host of the manager's URL: ``localhost`` for every address, IPv6 in brackets (#706)."""
    try:
        address = parse_address(host)
    except ValueError:  # a host name
        return host
    if address.is_unspecified:
        return "localhost"
    return f"[{address}]" if address.version == 6 else str(address)


def _build_summary_payload() -> dict:
    """Build the summary; host and port resolve as at the start (#313)."""
    host, port = get_manager_bind()
    manager_url = f"https://{_url_host(host)}:{port}"

    from django.contrib.auth import get_user_model
    User = get_user_model()
    admin = User.objects.filter(is_superuser=True).first()
    admin_username = admin.username if admin else ""

    from workers.models import ManagerSettings
    try:
        ms = ManagerSettings.objects.get(pk=1)
        key = enrollment_key.format_display(ms.enrollment_key)
    except ManagerSettings.DoesNotExist:
        key = ""

    return {
        "manager_url": manager_url,
        "admin_username": admin_username,
        "enrollment_key": key,
        "cert_fingerprint": runtime_state.cert_fingerprint or "",
    }


@extend_schema(
    tags=["Manager"],
    responses={200: ManagerSummaryResponse, 401: DetailResponse, 403: DetailResponse},
)
@api_view(["GET"])
# WorkerTokenAuthentication stays on purpose: a token caller then gets 403 (IsAdminSession), not 401.
@authentication_classes([BrowserSessionAuthentication, WorkerTokenAuthentication])
@permission_classes([IsAdminSession])
def manager_summary_view(request):
    """GET /api/manager/summary/ — admin-only post-setup summary."""
    response = Response(_build_summary_payload())
    response['Cache-Control'] = 'no-store'
    return response
