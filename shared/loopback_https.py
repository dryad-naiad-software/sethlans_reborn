# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One HTTPS GET to a Sethlans program on this computer.

Used by the launcher's health probe and the tray's worker poller. The
certificate is self-signed and not pinned here, so it is not checked; that is
safe only on this computer, so any other host is refused before anything is
sent. No proxy is used and no redirect is followed.
"""
from __future__ import annotations

import ipaddress
import ssl
import urllib.parse
import urllib.request


def is_loopback_url(url: str) -> bool:
    """True for a loopback address (``127.0.0.1``, ``::1``) or the name ``localhost``."""
    host = urllib.parse.urlsplit(url).hostname
    if host is None or host == "localhost":
        return host is not None
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect: the answer is a 200 from the URL asked."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def open_loopback(url: str, timeout: float):
    """The open response of one GET; a 3xx, 4xx or 5xx raises ``HTTPError``, another host ``ValueError``.

    ``timeout`` is for each step (connect, handshake, each read). The TLS context is fresh per call.
    """
    if not is_loopback_url(url):
        raise ValueError(f"not a loopback URL: {url!r}")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context), _NoRedirect())
    return opener.open(url, timeout=timeout)  # noqa: S310 - self-signed by design
