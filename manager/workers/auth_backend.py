# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The session backend: loads a signed-in user with the account and worker rows (UR-AC-2).

The role checks and the forced password change read ``account`` and
``worker_profile`` of ``request.user`` on every request; one joined query
loads them with the user instead of two more.
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend


class SessionModelBackend(ModelBackend):
    """``ModelBackend`` whose ``get_user`` joins the account and worker rows."""

    def get_user(self, user_id):
        UserModel = get_user_model()
        try:
            user = UserModel._default_manager.select_related('account', 'worker_profile').get(pk=user_id)
        except (UserModel.DoesNotExist, ValueError, OverflowError):
            return None
        return user if self.user_can_authenticate(user) else None
