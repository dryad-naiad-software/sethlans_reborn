# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``GET`` and ``POST /api/auth/signup/``: asking for an account (UR-SI-5)."""
from django.contrib.auth.hashers import make_password
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.decorators import api_view, authentication_classes, parser_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from sethlans_manager.parsers import FiniteJSONParser

from ..csrf_check import enforce_csrf
from ..refusals import Refusal
from ..serializers.users import SignUpRequest, SignUpResultResponse, SignUpStateResponse
from ..services import sign_up as service
from .auth_schema import CodedRefusal
from ._helpers import client_ip


@extend_schema(
    tags=['Auth'], methods=['GET'], responses=SignUpStateResponse,
    description="Whether the sign-up page is on, and whether a new account waits for an admin. Anyone may ask.",
)
@extend_schema(
    tags=['Auth'], methods=['POST'], request=SignUpRequest,
    responses={
        201: SignUpResultResponse, 400: OpenApiResponse(description="Field errors, or an unknown key."),
        403: CodedRefusal, 404: CodedRefusal, 429: CodedRefusal,
    },
    description=(
        "Ask for an account (JSON, CSRF token required). 201 state pending (waits for an admin) or active. "
        "429 per address (30 attempts and 5 new accounts an hour), farm wide (50 an hour) and at 100 pending."
    ),
)
@api_view(['GET', 'POST'])
@authentication_classes([])
@permission_classes([AllowAny])
@parser_classes([FiniteJSONParser])
def sign_up_view(request):
    """The state of sign-up, or one sign-up: limit, validate, hash, then the one transaction (UR-SI-5)."""
    row = service.settings_row()
    if request.method == 'GET':
        return Response({'enabled': row.signup_enabled, 'needs_approval': row.signup_needs_approval})
    enforce_csrf(request)
    if not row.signup_enabled:
        raise Refusal(404, 'signup_off', service.OFF_TEXT)
    address = client_ip(request)
    service.count_attempt(address)
    body = SignUpRequest(data=request.data)
    body.is_valid(raise_exception=True)
    data = body.validated_data
    state = service.sign_up(address, data['username'], make_password(data['password']), data.get('email', ''))
    return Response({'state': state}, status=201)
