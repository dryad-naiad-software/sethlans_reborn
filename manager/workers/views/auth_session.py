# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Session API views: CSRF bootstrap, sign in, sign out and the user's own info (UR-SI-1, UR-SI-2).
"""

import logging

from django.contrib.auth import logout
from django.views.decorators.csrf import ensure_csrf_cookie
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.decorators import api_view, authentication_classes, parser_classes, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from sethlans_manager.parsers import FiniteJSONParser

from .. import roles
from ..csrf_check import enforce_csrf
from ..models.accounts import NewProjectMode
from ..refusals import Refusal
from ..services import login_limits
from ..services.accounts import ensure_account
from ..services.second_step.session_mark import mark_of
from ..services.sign_in import check_credentials, start_session
from ..session_auth import BrowserSessionAuthentication
from ._helpers import client_ip as _get_client_ip
from .auth_schema import CodedRefusal, LoginRequest, SessionUserResponse

logger = logging.getLogger(__name__)

INVALID_TEXT = "Wrong username or password."
TOO_MANY_TEXT = "Too many login attempts. Try again later."
PENDING_TEXT = "Your account is waiting for an administrator to approve it."


def session_payload(user, account=None) -> dict:
    """The answer of sign in and ``GET auth/user/``."""
    if account is None:
        account = getattr(user, 'account', None)  # joined in by the session backend
    return {
        "username": user.username,
        "is_staff": user.is_staff,
        "is_admin": roles.is_admin(user),
        "may_send_unreal": bool(account and account.may_send_unreal),
        "must_change_password": bool(account and account.must_change_password),
        "new_project_mode": account.new_project_mode if account else NewProjectMode.GUIDED,
    }


@extend_schema(tags=['Auth'])
@api_view(['GET'])
@authentication_classes([])
@permission_classes([AllowAny])
@ensure_csrf_cookie
def csrf_view(request):
    """
    Bootstrap the CSRF cookie for the Angular app.

    The @ensure_csrf_cookie decorator forces Django to set the
    csrftoken cookie even on a GET request with no form.
    """
    return Response({"detail": "CSRF cookie set."})


@extend_schema(
    tags=['Auth'], request=LoginRequest,
    responses={
        200: SessionUserResponse,
        401: CodedRefusal,
        403: CodedRefusal,
        429: CodedRefusal,
    },
    description=(
        "Sign in with a username and password (JSON, CSRF token required). 401 for a wrong password, an unknown "
        "or a deactivated account; 403 waiting_for_approval for an account an admin has not approved, with the "
        "right password only; 429 too_many_attempts after 10 attempts in 5 minutes per address, 10 per username "
        "and address, or 100 per username."
    ),
)
@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
@parser_classes([FiniteJSONParser])
@ensure_csrf_cookie
def login_view(request):
    """Check the CSRF token, count the attempt, hash once, then sign in (UR-SI-1)."""
    enforce_csrf(request)
    body = request.data if isinstance(request.data, dict) else {}
    username, password = body.get('username'), body.get('password')
    username = username if isinstance(username, str) else ''
    password = password if isinstance(password, str) else ''
    attempt = login_limits.record_and_check(_get_client_ip(request), username)
    if attempt.blocked:
        raise Refusal(429, 'too_many_attempts', TOO_MANY_TEXT)
    credentials = check_credentials(username, password)
    if credentials.pending:
        raise Refusal(403, 'waiting_for_approval', PENDING_TEXT)
    user = credentials.user
    if user is None:
        raise Refusal(401, 'invalid_credentials', INVALID_TEXT)
    attempt.release()  # the counts hold failures only
    account = ensure_account(user)
    start_session(request, user, mark_of(user))
    return Response(session_payload(user, account))


@extend_schema(tags=['Auth'], request=None, responses={200: OpenApiResponse(description="Signed out.")})
@api_view(['POST'])
@authentication_classes([BrowserSessionAuthentication])
@permission_classes([IsAuthenticated])
def logout_view(request):
    """Destroy the current session; any signed-in session may do it (UR-SI-2)."""
    logout(request)
    return Response({"detail": "Logged out."})


@extend_schema(tags=['Auth'], responses={200: SessionUserResponse})
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def user_view(request):
    """Return the current authenticated user's info."""
    return Response(session_payload(request.user))
