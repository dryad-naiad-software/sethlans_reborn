# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Post-setup manager summary endpoint (``GET /api/manager/summary/``).

Returns the same payload that the old ``setup_summary_view`` served
during the wizard, but from the admin side of the house so enrolled
admins can re-fetch the enrollment key / fingerprint after setup
completes.
"""

from __future__ import annotations

import logging

from drf_spectacular.utils import extend_schema
from rest_framework.authentication import TokenAuthentication
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.permissions import IsAdminUser, IsAuthenticated
from rest_framework.response import Response

from sethlans_manager import runtime_state
from sethlans_manager.bind_config import get_manager_bind

from ..session_auth import BrowserSessionAuthentication

logger = logging.getLogger(__name__)


def _build_summary_payload() -> dict:
    """Build the summary; host and port resolve as at the start (#313)."""
    host, port = get_manager_bind()
    if host == "0.0.0.0":
        host = "localhost"
    manager_url = f"https://{host}:{port}"

    from django.contrib.auth import get_user_model
    User = get_user_model()
    admin = User.objects.filter(is_superuser=True).first()
    admin_username = admin.username if admin else ""

    from workers.models import ManagerSettings
    try:
        ms = ManagerSettings.objects.get(pk=1)
        enrollment_key = ms.enrollment_key
    except ManagerSettings.DoesNotExist:
        enrollment_key = ""

    return {
        "manager_url": manager_url,
        "admin_username": admin_username,
        "enrollment_key": enrollment_key,
        "cert_fingerprint": runtime_state.cert_fingerprint or "",
    }


@extend_schema(tags=["Manager"])
@api_view(["GET"])
@authentication_classes([BrowserSessionAuthentication, TokenAuthentication])
@permission_classes([IsAuthenticated, IsAdminUser])
def manager_summary_view(request):
    """GET /api/manager/summary/ — admin-only post-setup summary."""
    return Response(_build_summary_payload())
