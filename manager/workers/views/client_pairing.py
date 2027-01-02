# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``POST /api/client-pairing/``: make a pairing code (Blender add-on BA-MGR-3,
Unreal plugin UP-MGR-1).

Session auth with CSRF; any person (``IsPerson``); a code for the Unreal plugin needs the Unreal tick.
The answer carries the code, its expiry and the manager's certificate
fingerprint, which the user compares with the one the client shows.  At most
10 codes per user per 10 minutes.  The code is never logged.
"""

import logging

from django.views.decorators.debug import sensitive_variables
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, parser_classes, permission_classes
from rest_framework.exceptions import NotAuthenticated
from rest_framework.response import Response

from sethlans_manager import runtime_state
from sethlans_manager.parsers import FiniteJSONParser

from ..models import ClientKind
from ..permissions import IsPerson
from ..rate_limiter import InMemoryRateLimiter
from ..session_auth import BrowserSessionAuthentication
from ..serializers.client_tokens import DetailSerializer, PairingCodeRequestSerializer, PairingCodeSerializer
from ..services import client_pairing
from ..unreal_gate import require_unreal

logger = logging.getLogger(__name__)

# Keyed by user id; every code made counts (check_and_record).
_code_rate_limiter = InMemoryRateLimiter(max_attempts=10, window_seconds=600)

CERT_NOT_READY = "The manager's certificate is not ready."
TOO_MANY_CODES = "Too many codes; wait a few minutes."


@extend_schema(
    tags=['Client Pairing'],
    request=PairingCodeRequestSerializer,
    responses={
        201: PairingCodeSerializer,
        400: OpenApiResponse(description='{"detail": "Unknown keys: ..."} or {"client_kind": [...]}'),
        403: DetailSerializer,
        429: DetailSerializer,
        503: DetailSerializer,
    },
    description=(
        "Make a pairing code for an editor plug-in (the Blender add-on or the Unreal plugin). "
        "It works once, for 10 minutes; making a new one voids the user's other "
        "unused code of the same kind."
    ),
)
@api_view(['POST'])
@authentication_classes([BrowserSessionAuthentication])
@permission_classes([IsPerson])
# JSON only: a form or multipart body is 415 before anything is read.
@parser_classes([FiniteJSONParser])
@sensitive_variables('code', 'answer')
def client_pairing_view(request):
    """Make a code for the logged-in user (BA-MGR-3)."""
    body = PairingCodeRequestSerializer(data=request.data if request.data is not None else {})
    if not body.is_valid():
        return Response(body.errors, status=status.HTTP_400_BAD_REQUEST)
    if body.validated_data['client_kind'] == ClientKind.UNREAL:
        require_unreal(request)  # UR-ED-1: the page tells a user who must ask an admin first
    fingerprint = runtime_state.cert_fingerprint
    if fingerprint is None:
        return Response({"detail": CERT_NOT_READY}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    if _code_rate_limiter.check_and_record(request.user.pk):
        return Response({"detail": TOO_MANY_CODES}, status=status.HTTP_429_TOO_MANY_REQUESTS)
    try:
        code, expires_at = client_pairing.create_code(
            request.user, body.validated_data['client_kind'], session_key=request.session.session_key or '')
    except client_pairing.SessionEnded:
        raise NotAuthenticated() from None
    logger.info(
        "Client pairing code (%s) made by user id=%s", body.validated_data['client_kind'], request.user.pk,
    )
    answer = PairingCodeSerializer({"code": code, "expires_at": expires_at, "cert_fingerprint": fingerprint})
    return Response(answer.data, status=status.HTTP_201_CREATED)
