# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``POST /api/auth/login/second-step/``: the code after the right password."""

from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.debug import sensitive_variables
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.decorators import api_view, authentication_classes, parser_classes, permission_classes
from rest_framework.permissions import AllowAny

from sethlans_manager.parsers import FiniteJSONParser

from ..csrf_check import enforce_csrf
from ..refusals import Refusal
from ..services.second_step import half_sign_in, known_computers, totp
from ..services.second_step.browser_name import browser_name
from ._helpers import client_ip
from .auth_schema import CodedRefusal, SessionUserResponse
from .auth_second_step_schema import SecondStepSignInRequest
from .auth_session import signed_in


@sensitive_variables()
def _finish(request, typed, remember: bool) -> half_sign_in.Finished:
    """Finish the half-finished sign-in of this browser; an ended one is removed, a wrong code leaves it."""
    browser = browser_name(request.META.get('HTTP_USER_AGENT', '')) if remember else None
    try:
        half = half_sign_in.read(request.session)
        return half_sign_in.finish(half, typed, client_ip(request), browser)
    except Refusal as refusal:
        if refusal.detail['code'] == half_sign_in.EXPIRED_CODE:
            half_sign_in.forget(request.session)
        raise


@extend_schema(
    tags=['Auth'], request=SecondStepSignInRequest,
    responses={
        200: SessionUserResponse,
        400: OpenApiResponse(description="code_format (coded), or an unknown key or another field's errors."),
        401: CodedRefusal, 403: CodedRefusal, 409: CodedRefusal, 429: CodedRefusal,
    },
    description=(
        "Finish a sign in that answered 403 second_step_required (JSON, CSRF token required, the same browser, "
        "within 5 minutes). 401 wrong_code: try again; 401 sign_in_expired: the password has to be sent again. "
        "409 second_step_unreadable: only a paper code works. 429 too_many_attempts after 10 tries in 5 minutes per "
        "address, and for phone codes 10 in 5 minutes and 30 in 24 hours per account."
    ),
)
@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
@parser_classes([FiniteJSONParser])
@ensure_csrf_cookie
@sensitive_variables()
def login_second_step_view(request):
    """Read the code, finish the sign-in under the user's lock, then start the session."""
    enforce_csrf(request)
    body = SecondStepSignInRequest(data=request.data)
    body.is_valid(raise_exception=True)
    typed = totp.read_typed(body.validated_data['code'])
    done = _finish(request, typed, body.validated_data['remember'])
    computer = done.computer
    response = signed_in(request, done.user, done.mark, computer.pk if computer else None)
    if computer is not None:
        known_computers.set_cookie(response, done.user.pk, computer.token)
    response['Cache-Control'] = 'private, no-store'
    return response
