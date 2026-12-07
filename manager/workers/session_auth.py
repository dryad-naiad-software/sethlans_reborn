# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Session authentication that answers 401 to a browser with no session (#454).

DRF takes ``WWW-Authenticate`` from the first authenticator only. Plain
``SessionAuthentication`` gives none, so an expired session was a 403 and the
web app (which goes to the login page on 401 only) never sent the user there.
"""

from drf_spectacular.authentication import SessionScheme
from rest_framework.authentication import SessionAuthentication


class BrowserSessionAuthentication(SessionAuthentication):
    """``SessionAuthentication`` whose failures are 401 for a browser request."""

    def authenticate_header(self, request):
        # A request that carries an Authorization header (worker Token, client Bearer)
        # keeps DRF's old answer (None -> 403); only a browser request gets 401.
        # An empty Authorization header counts as none: 401 Session on purpose (no
        # product client sends one). A browser sending a cached ``Authorization: Basic``
        # keeps 403, as nothing here issues a Basic challenge.
        if request.META.get('HTTP_AUTHORIZATION'):
            return None
        return 'Session'


class BrowserSessionAuthenticationScheme(SessionScheme):
    """The schema keeps its ``cookieAuth`` scheme for the subclass."""

    target_class = BrowserSessionAuthentication
    priority = 0
