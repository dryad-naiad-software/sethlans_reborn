# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The forced password change (UR-SI-3).

An account an admin made or reset has ``must_change_password`` set. While it
is, every request of its session is refused with 403 ``password_change_required``
except the routes the web app needs to sign in and change the password; the
check is by the resolved URL name, never by path text. This module holds the
shared names and text; the middleware is
``sethlans_manager.middleware.password_change``.
"""

PASSWORD_CHANGE_TEXT = "You must change your password before you go on."
PASSWORD_CHANGE_CODE = 'password_change_required'

# The routes a session may still use: csrf, login, signup, user, own password, logout,
# and the web app's own page (the SPA catch-all, which serves the static app).
ALLOWED_URL_NAMES = frozenset({
    'auth-csrf', 'auth-login', 'auth-signup', 'auth-user', 'auth-password', 'auth-logout', 'web-app',
})
