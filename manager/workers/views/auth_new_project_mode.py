# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``PUT /api/auth/new-project-mode/``: how a person's new projects start, guided or advanced (#870)."""

from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.decorators import api_view, authentication_classes, parser_classes, permission_classes
from rest_framework.response import Response

from sethlans_manager.parsers import FiniteJSONParser

from ..models import Account
from ..permissions import IsPerson
from ..refusals import Refusal
from ..services.accounts import ensure_account
from ..session_auth import BrowserSessionAuthentication
from .auth_schema import CodedRefusal, NewProjectModeBody

GONE_TEXT = "This account is no longer active."


@extend_schema(
    tags=['Auth'], request=NewProjectModeBody,
    responses={
        200: NewProjectModeBody,
        400: OpenApiResponse(description="Another value, a missing or an unknown key: the field's errors."),
        401: OpenApiResponse(description="Not signed in."),
        403: CodedRefusal,
    },
    description=(
        "The signed-in user's own choice; GET /api/auth/user/ carries it. Session only (JSON, CSRF token required). "
        "403 password_change_required while the account must change its password."
    ),
)
@api_view(['PUT'])
@authentication_classes([BrowserSessionAuthentication])
@permission_classes([IsPerson])
@parser_classes([FiniteJSONParser])
def new_project_mode_view(request):
    """Store the caller's own choice; only this column is written.

    A route of its own: ``auth/user/`` stays open while a password change is due, this one does not.
    """
    body = NewProjectModeBody(data=request.data)
    body.is_valid(raise_exception=True)
    ensure_account(request.user)  # a person without a row yet, such as one made by createsuperuser
    if not Account.objects.filter(user_id=request.user.pk).update(**body.validated_data):
        raise Refusal(403, 'account_inactive', GONE_TEXT)  # deleted meanwhile
    return Response(body.data)
