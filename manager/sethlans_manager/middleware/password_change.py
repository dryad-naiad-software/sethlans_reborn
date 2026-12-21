# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Refuse every request of a session whose account must change its password (UR-SI-3).

Runs after ``AuthenticationMiddleware``. Only a request that carries a
session user is looked at (a worker's or a client token's request has none
here; ``ClientTokenAuthentication`` refuses a flagged account's tokens
itself). The route is matched by its resolved URL name against
``workers.password_change_gate.ALLOWED_URL_NAMES``, never by path text; a path
that resolves to nothing is left to answer 404.
"""
from django.urls import Resolver404, resolve

from workers.password_change_gate import ALLOWED_URL_NAMES, PASSWORD_CHANGE_CODE, PASSWORD_CHANGE_TEXT
from workers.refusals import refusal_response


class PasswordChangeMiddleware:
    """403 ``password_change_required`` for a flagged session, but for the allowed routes."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if user is not None and user.is_authenticated and self._must_change(user) and not self._allowed(request):
            return refusal_response(403, PASSWORD_CHANGE_CODE, PASSWORD_CHANGE_TEXT)
        return self.get_response(request)

    @staticmethod
    def _must_change(user) -> bool:
        # ``account`` is joined in by the session backend: no query here.
        account = getattr(user, 'account', None)
        return bool(account is not None and account.must_change_password)

    @staticmethod
    def _allowed(request) -> bool:
        try:
            match = resolve(request.path_info, urlconf=getattr(request, 'urlconf', None))
        except Resolver404:
            return True
        return match.url_name in ALLOWED_URL_NAMES
