# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``/api/docs/`` and ``/api/schema/``, for a signed-in admin only.

The page runs in the admin's session, so it loads nothing but this manager's
own files (Swagger UI comes with the package ``drf-spectacular-sidecar``) and
its content policy tells the browser to refuse anything else.
"""
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerSplitView
from rest_framework.renderers import JSONRenderer

from ..permissions import IsAdminSession
from ..session_auth import BrowserSessionAuthentication

# Swagger UI sets styles in the page; its icons are ``data:`` pictures and a picture answer is shown from a ``blob:``.
CONTENT_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
    "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


class AdminDocsMixin:
    """Admin session only; a refusal is the API's usual JSON, not the view's own format."""

    authentication_classes = [BrowserSessionAuthentication]
    permission_classes = [IsAdminSession]

    def handle_exception(self, exc):
        self.request.accepted_renderer = JSONRenderer()
        self.request.accepted_media_type = JSONRenderer.media_type
        return super().handle_exception(exc)


class ApiSchemaView(AdminDocsMixin, SpectacularAPIView):
    """The OpenAPI schema."""


class ApiDocsView(AdminDocsMixin, SpectacularSwaggerSplitView):
    """The Swagger UI page, and with ``?script`` the script that starts it (no inline script)."""

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response['Content-Security-Policy'] = CONTENT_POLICY
        # The start script holds the session's CSRF token: no other page may load it, and nothing keeps it.
        response['Cross-Origin-Resource-Policy'] = 'same-origin'
        response['Cache-Control'] = 'no-store'
        return response
