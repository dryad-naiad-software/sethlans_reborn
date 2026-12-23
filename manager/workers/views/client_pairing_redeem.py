# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``POST /api/client-pairing/redeem/``: a client redeems a code for its token
(Blender add-on BA-MGR-4).

Anonymous (no authentication class, so no session and no CSRF).  The order
follows ``views/enroll.py``:

1. per-address limiter (IPv6 by /64): 10 failures in 300 s, then 429;
2. shape errors: 400, not counted as a failure;
3. no live code of this kind, or its user is inactive: a failure, 403
   (one message for wrong, expired and used codes);
4. the user already has 20 tokens: 409, the code stays unused;
5. the code is marked used with a conditional update and the token is made
   in one transaction (``services.client_pairing.redeem_code``); a lost race
   is the 403 of step 3;
6. 201 with the token, shown only here.

The code, the token and their hashes are never logged.
"""

import logging

from django.views.decorators.debug import sensitive_variables
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, parser_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from shared.address_key import address_key
from shared.version import get_version
from sethlans_manager.parsers import FiniteJSONParser

from ..models import ClientKind
from ..rate_limiter import InMemoryRateLimiter
from ..serializers.client_tokens import (
    DetailSerializer, PairingRedeemRequestSerializer, PairingRedeemResponseSerializer,
)
from ..services import client_pairing
from ._helpers import client_ip

logger = logging.getLogger(__name__)

# Only wrong, expired or used codes count; shape errors do not.
_redeem_rate_limiter = InMemoryRateLimiter(max_attempts=10, window_seconds=300)

TOO_MANY_ATTEMPTS = "Too many attempts. Try again later."
INVALID_CODE = "Invalid or expired code."
TOO_MANY_COMPUTERS = (
    f"This account has {client_pairing.MAX_TOKENS_PER_USER} connected computers; revoke one first."
)


@extend_schema(
    tags=['Client Pairing'],
    request=PairingRedeemRequestSerializer,
    responses={
        201: PairingRedeemResponseSerializer,
        400: OpenApiResponse(description='A field error object, or {"detail": "Unknown keys: ..."}.'),
        403: DetailSerializer,
        409: DetailSerializer,
        429: DetailSerializer,
    },
    description=(
        "Redeem a pairing code for a client token (one per computer). "
        "The token is in this answer only; the manager keeps its hash."
    ),
)
@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
# JSON only: a form or multipart body is 415 before anything is read.
@parser_classes([FiniteJSONParser])
@sensitive_variables('body', 'data', 'issued', 'answer')
def client_pairing_redeem_view(request):
    """Redeem a code (BA-MGR-4)."""
    ip = client_ip(request)
    limit_key = address_key(ip)
    if _redeem_rate_limiter.is_rate_limited(limit_key):
        return Response({"detail": TOO_MANY_ATTEMPTS}, status=status.HTTP_429_TOO_MANY_REQUESTS)

    body = PairingRedeemRequestSerializer(data=request.data)
    if not body.is_valid():
        return Response(body.errors, status=status.HTTP_400_BAD_REQUEST)
    data = body.validated_data

    try:
        issued = client_pairing.redeem_code(
            code=data['code'],
            client_kind=data['client_kind'],
            computer_name=data['computer_name'],
            client_version=data['client_version'],
            host_version=data['host_version'],
        )
    except client_pairing.InvalidCode:
        _redeem_rate_limiter.record_attempt(limit_key)
        return Response({"detail": INVALID_CODE}, status=status.HTTP_403_FORBIDDEN)
    except client_pairing.TooManyComputers:
        return Response({"detail": TOO_MANY_COMPUTERS}, status=status.HTTP_409_CONFLICT)

    row = issued.row
    label = dict(ClientKind.choices).get(row.client_kind, row.client_kind)
    logger.info("%s client '%s' paired for user id=%s from %s", label, row.name, row.user_id, ip)
    answer = PairingRedeemResponseSerializer({
        "token": issued.token,
        "token_id": row.pk,
        "name": row.name,
        "username": row.user.get_username(),
        "addon_version": get_version(),
    })
    return Response(answer.data, status=status.HTTP_201_CREATED)
