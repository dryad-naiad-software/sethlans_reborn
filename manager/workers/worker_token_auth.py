# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
DRF ``Token`` authentication for worker agents only (UR-SI-3).

The ``Token`` table can hold a row for any user (``drf_create_token``, the
shell). A person signs in with a session or a client token, so a ``Token``
whose user is not a worker's service account is refused like an unknown one.
"""
from rest_framework import exceptions
from rest_framework.authentication import TokenAuthentication


class WorkerTokenAuthentication(TokenAuthentication):
    """``Authorization: Token <key>`` for a worker's service user."""

    def authenticate_credentials(self, key):
        user, token = super().authenticate_credentials(key)
        if not hasattr(user, 'worker_profile'):
            raise exceptions.AuthenticationFailed('Invalid token.')
        return user, token
