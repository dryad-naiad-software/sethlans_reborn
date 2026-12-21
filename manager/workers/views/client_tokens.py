# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Connected computers (Blender add-on BA-MGR-7, -8).

- ``GET /api/client-tokens/``: session auth, any person (``IsPerson``); the client tokens of the
  caller's own computers (an admin: every one), newest first (UR-ED-2).  No create, update or retrieve.
- ``DELETE /api/client-tokens/<id>/``: revoke (delete the row), 204; another person's token is a 404.
- ``GET /api/client-tokens/me/`` and ``DELETE .../me/``: the calling client
  token only (``Authorization: Bearer``): check the connection, or revoke
  it (the client's Disconnect).  A session gets 401 there.
"""

import logging

from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import BasePermission
from rest_framework.response import Response

from shared.version import get_version

from ..client_token_auth import ClientTokenAuthentication
from ..models import ClientKind, ClientToken
from ..ownership import OwnedQuerysetMixin
from ..permissions import IsPerson
from ..session_auth import BrowserSessionAuthentication
from ..serializers.client_tokens import ClientTokenMeSerializer, ClientTokenSerializer, DetailSerializer

logger = logging.getLogger(__name__)

_TAGS = ['Client Pairing']


class IsClientToken(BasePermission):
    """The caller authenticated with a client token."""

    def has_permission(self, request, view):
        return isinstance(request.auth, ClientToken)


def _label(client_token):
    return dict(ClientKind.choices).get(client_token.client_kind, client_token.client_kind)


def _revoke(client_token, user):
    """Delete the token's row and log who revoked it (never the token or its hash)."""
    name, label = client_token.name, _label(client_token)
    client_token.delete()
    logger.info("%s client '%s' revoked by user id=%s", label, name, user.pk)


@extend_schema_view(
    list=extend_schema(tags=_TAGS, responses={200: ClientTokenSerializer(many=True), 403: DetailSerializer}),
    destroy=extend_schema(tags=_TAGS, responses={204: None, 403: DetailSerializer, 404: DetailSerializer}),
)
class ClientTokenViewSet(OwnedQuerysetMixin, mixins.ListModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """The connected computers, and the calling computer's own token (``me``)."""

    authentication_classes = [BrowserSessionAuthentication]
    permission_classes = [IsPerson]
    serializer_class = ClientTokenSerializer
    queryset = ClientToken.objects.select_related('user').order_by('-created_at')

    def perform_destroy(self, instance):
        _revoke(instance, self.request.user)

    @extend_schema(methods=['GET'], tags=_TAGS, responses={200: ClientTokenMeSerializer, 401: DetailSerializer})
    @extend_schema(methods=['DELETE'], tags=_TAGS, responses={204: None, 401: DetailSerializer})
    @action(
        detail=False, methods=['get', 'delete'], url_path='me',
        authentication_classes=[ClientTokenAuthentication], permission_classes=[IsClientToken],
    )
    def me(self, request):
        """This computer's connection (GET), or its Disconnect (DELETE)."""
        client_token = request.auth
        if request.method == 'DELETE':
            _revoke(client_token, request.user)
            return Response(status=status.HTTP_204_NO_CONTENT)
        answer = ClientTokenMeSerializer({
            "token_id": client_token.pk,
            "name": client_token.name,
            "username": request.user.get_username(),
            "addon_version": get_version(),
        })
        return Response(answer.data)
