# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Cross-view helpers shared between the heartbeat and enrollment endpoints.

Kept deliberately small — anything specific to one endpoint stays in the
endpoint's own module.
"""

from shared import proxy_trust


def client_ip(request) -> str:
    """Return the client's IP address.

    ``X-Forwarded-For`` counts only on a request that came through Caddy:
    Caddy sets the per-start secret header (:mod:`shared.proxy_trust`) and
    the manager was given the same secret. Caddy replaces a client's own
    ``X-Forwarded-For``; the last entry is the address Caddy saw. Every
    other request, including a direct caller on loopback that sends the
    header itself, is known by ``REMOTE_ADDR`` (issue #420). An empty
    string is returned if neither is present.
    """
    meta = request.META
    xff = meta.get("HTTP_X_FORWARDED_FOR")
    if xff and proxy_trust.is_trusted(meta.get(proxy_trust.SECRET_META_KEY)):
        return xff.split(",")[-1].strip()
    return meta.get("REMOTE_ADDR", "")
