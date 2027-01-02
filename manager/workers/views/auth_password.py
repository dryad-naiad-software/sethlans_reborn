# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``POST /api/auth/password/``: a person changes their own password (UR-SI-4)."""

from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, parser_classes, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from sethlans_manager.password_rules import password_problems
from sethlans_manager.parsers import FiniteJSONParser

from ..permissions import IsPerson
from ..refusals import Refusal
from ..services import login_limits
from ..services.own_password import change_own_password
from ..session_auth import BrowserSessionAuthentication
from .auth_schema import CodedRefusal, OwnPasswordRequest

TOO_MANY_TEXT = "Too many wrong passwords. Try again later."
SAME_TEXT = "The new password must differ from the current one."


@extend_schema(
    tags=['Auth'], request=OwnPasswordRequest,
    responses={
        204: OpenApiResponse(description="Changed; this session stays, every other session ends."),
        400: OpenApiResponse(description="wrong_password (coded), or the new password's field errors."),
        409: CodedRefusal, 429: CodedRefusal,
    },
    description="Session only (JSON, CSRF token required). 10 tries in 5 minutes per account, then 429.",
)
@api_view(['POST'])
@authentication_classes([BrowserSessionAuthentication])
@permission_classes([IsPerson])
@parser_classes([FiniteJSONParser])
def own_password_view(request):
    """Check the new password, count the attempt, verify and hash outside the lock, then write (UR-SI-4)."""
    body = OwnPasswordRequest(data=request.data)
    body.is_valid(raise_exception=True)
    current, new = body.validated_data['current_password'], body.validated_data['new_password']
    user = request.user
    problems = password_problems(new, user.username, user.email)
    if not problems and new == current:
        problems = [SAME_TEXT]
    if problems:
        raise ValidationError({'new_password': problems})
    if login_limits.by_password_account.check_and_record(str(user.pk)):
        raise Refusal(429, 'too_many_attempts', TOO_MANY_TEXT)
    session = change_own_password(user, current, new, request.session.session_key)
    login_limits.by_password_account.forget(str(user.pk))
    # On Django's own request, not on the view's wrapper: its middleware sends the cookie with the new key.
    request._request.session = session
    return Response(status=status.HTTP_204_NO_CONTENT)
