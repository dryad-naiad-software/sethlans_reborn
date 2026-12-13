# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Cross-view helpers shared between the heartbeat and enrollment endpoints.

Kept deliberately small — anything specific to one endpoint stays in the
endpoint's own module.
"""


def client_ip(request) -> str:
    """Return the client's IP address.

    Preference order: the first entry in ``X-Forwarded-For`` (if a proxy
    is in front of the manager) falling back to ``REMOTE_ADDR``.  An
    empty string is returned if neither is present.
    """
    xff = request.META.get("HTTP_X_FORWARDED_FOR")
    if xff:
        return xff.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "")
