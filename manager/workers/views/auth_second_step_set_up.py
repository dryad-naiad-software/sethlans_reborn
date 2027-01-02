# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``/api/auth/second-step/`` ``start/``, ``confirm/``, ``backup-codes/`` and ``off/``: a person's own phone code.

A wrong password or code is 400 here, never 401: the web app takes a 401 for a lost session.
"""

from django.views.decorators.debug import sensitive_variables
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.decorators import api_view, authentication_classes, parser_classes, permission_classes
from rest_framework.response import Response

from sethlans_manager.parsers import FiniteJSONParser

from ..permissions import IsPerson
from ..services.second_step import set_up, totp
from ..session_auth import BrowserSessionAuthentication
from ._helpers import client_ip
from .auth_schema import CodedRefusal
from .auth_second_step_schema import (
    BackupCodesResponse, SecondStepConfirmRequest, SecondStepProofRequest, SecondStepStartRequest,
    SecondStepStartResponse,
)

_BAD_REQUEST = OpenApiResponse(
    description="Coded (wrong_password, code_required, code_format, wrong_code, clock_differs), or field errors.")
_REFUSED = {400: _BAD_REQUEST, 401: OpenApiResponse(description="Not signed in."), 403: CodedRefusal, 409: CodedRefusal}
_TOO_MANY = {429: CodedRefusal}


def _private(data: dict) -> Response:
    """An answer that is shown once and kept nowhere."""
    response = Response(data)
    response['Cache-Control'] = 'private, no-store'
    return response


@sensitive_variables()
def _data(serializer_class, request) -> dict:
    body = serializer_class(data=request.data)
    body.is_valid(raise_exception=True)
    return body.validated_data


@extend_schema(
    tags=['Auth'], request=SecondStepStartRequest, responses={200: SecondStepStartResponse, **_REFUSED, **_TOO_MANY},
    description=(
        "Begin to set up the phone code, or a new phone (session only, JSON, CSRF token required). Nothing changes "
        "until confirm/, within 10 minutes. Needs the password, and a code too while it is on (400 code_required)."
    ),
)
@api_view(['POST'])
@authentication_classes([BrowserSessionAuthentication])
@permission_classes([IsPerson])
@parser_classes([FiniteJSONParser])
@sensitive_variables()
def start_view(request):
    """A new secret, as picture, key and address."""
    data = _data(SecondStepStartRequest, request)
    raw = data.get('code')
    typed = None if raw is None else totp.read_typed(raw)
    return _private(set_up.start(
        request.user, data['password'], typed, client_ip(request), request.session.session_key))


@extend_schema(
    tags=['Auth'], request=SecondStepConfirmRequest, responses={200: BackupCodesResponse, **_REFUSED},
    description=(
        "Turn the phone code on with the first code of the phone; the answer holds the paper codes, once. Every other "
        "session of the account ends. 400 clock_differs: the code is right for another time; 409 set_up_expired after "
        "10 minutes or 20 wrong codes."
    ),
)
@api_view(['POST'])
@authentication_classes([BrowserSessionAuthentication])
@permission_classes([IsPerson])
@parser_classes([FiniteJSONParser])
@sensitive_variables()
def confirm_view(request):
    """Turn it on."""
    typed = totp.read_typed(_data(SecondStepConfirmRequest, request)['code'])
    return _private({'backup_codes': set_up.confirm(request.user.pk, typed, request.session.session_key)})


@extend_schema(
    tags=['Auth'], request=SecondStepProofRequest, responses={200: BackupCodesResponse, **_REFUSED, **_TOO_MANY},
    description="Ten new paper codes in place of the old ones, shown once. Needs the password and a code.",
)
@api_view(['POST'])
@authentication_classes([BrowserSessionAuthentication])
@permission_classes([IsPerson])
@parser_classes([FiniteJSONParser])
@sensitive_variables()
def backup_codes_view(request):
    """New paper codes."""
    data = _data(SecondStepProofRequest, request)
    return _private({'backup_codes': set_up.new_backup_codes(
        request.user, data['password'], totp.read_typed(data['code']), client_ip(request),
        request.session.session_key)})


@extend_schema(
    tags=['Auth'], request=SecondStepProofRequest,
    responses={204: OpenApiResponse(description="Off; this session stays, every other one ends."),
               **_REFUSED, **_TOO_MANY},
    description="Turn the phone code off. Needs the password and a code; connected editors stay.",
)
@api_view(['POST'])
@authentication_classes([BrowserSessionAuthentication])
@permission_classes([IsPerson])
@parser_classes([FiniteJSONParser])
@sensitive_variables()
def turn_off_view(request):
    """Turn it off."""
    data = _data(SecondStepProofRequest, request)
    set_up.turn_off(request.user, data['password'], totp.read_typed(data['code']), client_ip(request),
                    request.session.session_key)
    return Response(status=204)
