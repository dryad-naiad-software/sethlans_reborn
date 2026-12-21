# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
An explicit CSRF check for views that take no session authenticator (UR-SI-1).

DRF views are CSRF-exempt and only ``SessionAuthentication`` checks the token.
Sign in has no session yet, so it calls :func:`enforce_csrf` itself; the check
is the stock one (cookie and header, origin and referer over HTTPS).
"""
from rest_framework.authentication import CSRFCheck

from .refusals import Refusal

CSRF_TEXT = "The page is out of date. Reload it and try again."


def enforce_csrf(request) -> None:
    """Raise a coded 403 ``csrf_failed`` unless ``request`` carries a valid CSRF token."""
    check = CSRFCheck(lambda _request: None)
    check.process_request(request)
    if check.process_view(request, None, (), {}):
        raise Refusal(403, 'csrf_failed', CSRF_TEXT)
