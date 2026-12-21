# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``ClientTokenAuthentication``: ``Authorization: Bearer <token>`` for client
tokens (Blender add-on BA-MGR-5).

- A missing header, or one whose keyword is not ``Bearer``, returns ``None``,
  so DRF's ``Token`` path is untouched.
- A token that does not start with ``sbt_`` or is longer than 64 characters
  fails before any query.  The lookup is by the token's SHA-256 (indexed);
  the token has 256 random bits, so no constant-time compare is needed.
- No row, or an inactive user: 401 ``{"detail": "Invalid or revoked token."}``.
- An account that must change its password (UR-SI-3): 403 ``password_change_required``.
- Success returns ``(user, client_token)`` and writes ``last_used_at`` and
  ``last_used_ip`` at most once a minute.

It is not in ``DEFAULT_AUTHENTICATION_CLASSES``: only the views of
``client_token_scope.py`` and ``client-tokens/me/`` use it.  The OpenAPI
security scheme (``clientTokenAuth``) is registered here, so importing this
module before schema generation is enough.
"""

import ipaddress
import logging
from datetime import timedelta

from django.db import OperationalError
from django.db.models import Q
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from drf_spectacular.extensions import OpenApiAuthenticationExtension
from drf_spectacular.plumbing import build_bearer_security_scheme_object
from rest_framework import exceptions
from rest_framework.authentication import BaseAuthentication, get_authorization_header

from .models import ClientToken
from .refusals import Refusal
from .password_change_gate import PASSWORD_CHANGE_TEXT
from .services.client_pairing import TOKEN_MAX_LENGTH, TOKEN_PREFIX, hash_token

logger = logging.getLogger(__name__)

KEYWORD = 'Bearer'
INVALID_TOKEN = "Invalid or revoked token."
LAST_USED_INTERVAL = timedelta(seconds=60)


def bearer_keyword(request) -> bool:
    """``True`` when the request's ``Authorization`` header uses the ``Bearer`` keyword."""
    parts = get_authorization_header(request).split()
    return bool(parts) and parts[0].lower() == KEYWORD.lower().encode('ascii')


def _stored_ip(request):
    """The caller's address, or ``None`` when it is not a plain IP address.

    A bad ``X-Forwarded-For`` value is stored as ``None``, never a 500.  A
    scoped IPv6 address (``fe80::1%eth0``) is also ``None``: not every
    database column takes a zone.
    """
    # Imported here: ``workers.views`` imports this module (through the scope mixin).
    from .views._helpers import client_ip

    try:
        address = ipaddress.ip_address(client_ip(request))
    except ValueError:
        return None
    if getattr(address, 'scope_id', None):
        return None
    return str(address)


def _note_use(client_token, request):
    """Write ``last_used_at`` and ``last_used_ip`` at most once a minute.

    The loaded row answers first, so most calls write nothing; the
    conditional UPDATE settles two calls at once.  The value is advisory: a
    database error here (such as "database is locked") is logged, never a
    500.  Authentication runs outside any ``atomic()`` block.
    """
    now = timezone.now()
    cutoff = now - LAST_USED_INTERVAL
    if client_token.last_used_at is not None and client_token.last_used_at >= cutoff:
        return
    stale = Q(last_used_at__isnull=True) | Q(last_used_at__lt=cutoff)
    try:
        ClientToken.objects.filter(stale, pk=client_token.pk).update(
            last_used_at=now, last_used_ip=_stored_ip(request),
        )
    except OperationalError as exc:
        logger.warning("Client token id=%s: last use not written (%s)", client_token.pk, exc.__class__.__name__)


class ClientTokenAuthentication(BaseAuthentication):
    """``Authorization: Bearer sbt_...`` -> ``(user, ClientToken)`` (BA-MGR-5)."""

    @sensitive_variables('parts', 'token')
    def authenticate(self, request):
        parts = get_authorization_header(request).split()
        if not parts or parts[0].lower() != KEYWORD.lower().encode('ascii'):
            return None
        if len(parts) != 2:
            raise exceptions.AuthenticationFailed(INVALID_TOKEN)
        try:
            token = parts[1].decode('ascii')
        except UnicodeDecodeError:
            raise exceptions.AuthenticationFailed(INVALID_TOKEN) from None
        if not token.startswith(TOKEN_PREFIX) or len(token) > TOKEN_MAX_LENGTH:
            raise exceptions.AuthenticationFailed(INVALID_TOKEN)
        try:
            client_token = ClientToken.objects.select_related('user', 'user__account').get(key_hash=hash_token(token))
        except ClientToken.DoesNotExist:
            raise exceptions.AuthenticationFailed(INVALID_TOKEN) from None
        if not client_token.user.is_active:
            raise exceptions.AuthenticationFailed(INVALID_TOKEN)
        account = getattr(client_token.user, 'account', None)
        if account is not None and account.must_change_password:
            # UR-SI-3: the forced change stops this account's computers too.
            raise Refusal(403, 'password_change_required', PASSWORD_CHANGE_TEXT)
        _note_use(client_token, request)
        return client_token.user, client_token

    def authenticate_header(self, request):
        return KEYWORD


class ClientTokenAuthenticationScheme(OpenApiAuthenticationExtension):
    """The ``clientTokenAuth`` security scheme: ``Authorization: Bearer <token>``."""

    target_class = ClientTokenAuthentication
    name = 'clientTokenAuth'

    def get_security_definition(self, auto_schema):
        return build_bearer_security_scheme_object('Authorization', 'Bearer')
