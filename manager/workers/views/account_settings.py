# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``GET`` and ``PUT /api/account-settings/``: sign-up and scene limit settings (UR-MG-6)."""
import logging

from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework.decorators import api_view, authentication_classes, parser_classes, permission_classes
from rest_framework.response import Response

from sethlans_manager.parsers import FiniteJSONParser

from ..models import ManagerSettings
from ..permissions import IsAdminSession
from ..serializers.users import AccountSettingsBody, AccountSettingsResponse
from ..services.row_locks import lock_own_rows
from ..session_auth import BrowserSessionAuthentication

logger = logging.getLogger(__name__)
FIELDS = ('signup_enabled', 'signup_needs_approval', 'user_scene_limit_gb')


def _payload(row) -> dict:
    return {name: getattr(row, name) for name in FIELDS}


@extend_schema(tags=['Management UI'], methods=['GET'], responses=AccountSettingsResponse)
@extend_schema(
    tags=['Management UI'], methods=['PUT'], request=AccountSettingsBody, responses=AccountSettingsResponse,
    description="All three settings at once; user_scene_limit_gb null means no limit. Admin session only.",
)
@api_view(['GET', 'PUT'])
@authentication_classes([BrowserSessionAuthentication])
@permission_classes([IsAdminSession])
@parser_classes([FiniteJSONParser])
def account_settings_view(request):
    """Read or store the account settings; only these fields are saved (``update_fields``)."""
    if request.method == 'GET':
        return Response(_payload(ManagerSettings.objects.get(pk=1)))
    body = AccountSettingsBody(data=request.data)
    body.is_valid(raise_exception=True)
    with transaction.atomic():
        row = lock_own_rows(ManagerSettings.objects.filter(pk=1)).get()
        for name in FIELDS:
            setattr(row, name, body.validated_data[name])
        row.save(update_fields=list(FIELDS))
    logger.info("Account settings changed by user id=%s: %s.", request.user.pk, _payload(row))
    return Response(_payload(row))
