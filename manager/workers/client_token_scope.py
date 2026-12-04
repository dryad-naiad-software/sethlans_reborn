# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scope of a client token (Blender add-on BA-MGR-6).

``ClientTokenGateMixin`` fits any ``APIView``: it adds
``ClientTokenAuthentication`` after session and DRF token auth, and its
``check_permissions`` refuses a client token (403) on every
``client_scope_key`` outside ``CLIENT_KIND_ACTIONS[kind]`` before the view's
own permissions run, so an ``@action(permission_classes=...)`` cannot skip
it.  The kind always comes from ``request.auth.client_kind``.

``ClientTokenScopeMixin`` is the first base of the project, asset, job and
animation viewsets.  For a client token's ``create`` the order is fixed:

1. kind selector (403): a project's ``renderer``, an asset's ``source_type``;
2. unknown body keys (400, ``{"detail": "Unknown keys: ..."}``);
3. the serializer's validation (400);
4. ``check_client_create`` (403): the related row's renderer.

A body that is not a mapping skips steps 1 and 2; validation answers 400.
Lists filter only ``('project', 'list')`` and ``('asset', 'list')`` to the
kind's renderers; every other queryset is unchanged.  Callers that are not
client tokens see no change at all.
"""

from collections.abc import Mapping

from rest_framework.authentication import SessionAuthentication, TokenAuthentication
from rest_framework.exceptions import PermissionDenied, ValidationError

from .client_token_auth import ClientTokenAuthentication, bearer_keyword
from .client_token_kinds import (
    CLIENT_KIND_ACTIONS, CLIENT_KIND_RENDERERS, CLIENT_KIND_SOURCE_TYPES, CREATE_KEYS,
)
from .constants import AssetSourceType, Renderer
from .models import ClientKind, ClientToken
from .strict_json import unknown_keys

# Step 1 per basename: (body key, its default, the per-kind table of allowed values).
_KIND_SELECTORS = {
    'project': ('renderer', Renderer.BLENDER, CLIENT_KIND_RENDERERS),
    'asset': ('source_type', AssetSourceType.BLEND_FILE, CLIENT_KIND_SOURCE_TYPES),
}

# The list filters per basename: the lookup that must be in the kind's renderers.
_LIST_FILTERS = {
    'project': 'renderer__in',
    'asset': 'project__renderer__in',
}


def denied_message(client_kind) -> str:
    """``Not allowed for a Blender connection.``"""
    label = dict(ClientKind.choices).get(client_kind, str(client_kind))
    return f"Not allowed for a {label} connection."


def client_token_of(request):
    """The request's ``ClientToken``, or ``None`` for every other caller."""
    auth = getattr(request, 'auth', None)
    return auth if isinstance(auth, ClientToken) else None


def _renderer_allowed(client_kind, renderer) -> bool:
    return renderer in CLIENT_KIND_RENDERERS.get(client_kind, ())


def _check_asset(client_kind, data):
    project = data.get('project')
    return project is None or _renderer_allowed(client_kind, project.renderer)


def _check_job(client_kind, data):
    asset = data.get('asset')
    return asset is None or _renderer_allowed(client_kind, asset.project.renderer)


def _check_animation(client_kind, data):
    project, asset = data.get('project'), data.get('asset')
    if project is not None and not _renderer_allowed(client_kind, project.renderer):
        return False
    return asset is None or _renderer_allowed(client_kind, asset.project.renderer)


_CREATE_CHECKERS = {
    'asset': _check_asset,
    'job': _check_job,
    'animation': _check_animation,
}


class ClientTokenGateMixin:
    """Client tokens may call only their kind's actions (BA-MGR-6, the gate)."""

    authentication_classes = [SessionAuthentication, TokenAuthentication, ClientTokenAuthentication]

    def client_scope_key(self, request):
        """``(basename, action)`` on a viewset; an ``APIView`` overrides it.

        Without an override it is ``(None, None)``, which is in no table: a
        clean 403 for a client token, never a 500.
        """
        return getattr(self, 'basename', None), getattr(self, 'action', None)

    def check_permissions(self, request):
        client_token = client_token_of(request)
        if client_token is not None:
            allowed = CLIENT_KIND_ACTIONS.get(client_token.client_kind, ())
            if self.client_scope_key(request) not in allowed:
                raise PermissionDenied(denied_message(client_token.client_kind))
        super().check_permissions(request)

    def get_authenticate_header(self, request):
        """``Bearer`` for a ``Bearer`` request, so a revoked token is 401 here too.

        DRF takes the header from the first authenticator only (session, so
        403); browser and worker-token answers stay as they are.
        """
        if bearer_keyword(request) and any(
            isinstance(auth, ClientTokenAuthentication) for auth in self.get_authenticators()
        ):
            return ClientTokenAuthentication().authenticate_header(request)
        return super().get_authenticate_header(request)


class ClientTokenScopeMixin(ClientTokenGateMixin):
    """The gate plus the create and list rules of the four scoped viewsets (BA-MGR-6)."""

    def get_queryset(self):
        queryset = super().get_queryset()
        client_token = client_token_of(getattr(self, 'request', None))
        lookup = _LIST_FILTERS.get(getattr(self, 'basename', None))
        if client_token is None or lookup is None or getattr(self, 'action', None) != 'list':
            return queryset
        return queryset.filter(**{lookup: CLIENT_KIND_RENDERERS.get(client_token.client_kind, ())})

    def create(self, request, *args, **kwargs):
        if client_token_of(request) is not None:
            self.check_client_keys(request)
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        self.check_client_create(serializer)
        super().perform_create(serializer)

    def check_client_keys(self, request):
        """Steps 1 and 2 for a client token's create; raises, never returns a response.

        Raises:
            PermissionDenied: the kind selector's value is not the kind's (or not a ``str``).
            ValidationError: ``{"detail": "Unknown keys: <keys>."}``.
        """
        client_token = client_token_of(request)
        data = request.data
        if client_token is None or not isinstance(data, Mapping):
            return
        kind = client_token.client_kind
        basename = getattr(self, 'basename', None)
        selector = _KIND_SELECTORS.get(basename)
        if selector is not None:
            key, default, table = selector
            value = data.get(key, default)
            if not isinstance(value, str) or value not in table.get(kind, ()):
                raise PermissionDenied(denied_message(kind))
        unknown = unknown_keys(data, CREATE_KEYS.get(kind, {}).get(basename, frozenset()))
        if unknown:
            raise ValidationError({'detail': f"Unknown keys: {', '.join(unknown)}."})

    def check_client_create(self, serializer):
        """Step 4: the related row's renderer must be the kind's (403); other callers pass.

        Runs after validation and before ``save``.  A basename with no
        checker passes.
        """
        client_token = client_token_of(getattr(self, 'request', None))
        if client_token is None:
            return
        checker = _CREATE_CHECKERS.get(getattr(self, 'basename', None))
        if checker is not None and not checker(client_token.client_kind, serializer.validated_data):
            raise PermissionDenied(denied_message(client_token.client_kind))
