# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Treat a session from before a change of the second step as signed out.

Runs directly after ``AuthenticationMiddleware``, so everything behind it sees an
anonymous request. No query is added while the session fits its account: the account is
joined in by the session backend, and the user was going to be loaded anyway.

It never writes, empties or removes the session, and the cookie stays. A request that runs
beside the change must not be able to undo it.
"""
from django.contrib.auth.models import AnonymousUser

from workers.services.second_step.session_mark import current_session


class SessionMarkMiddleware:
    """A signed-in request whose session no longer fits its account goes on as an anonymous one."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = request.user
        if user.is_authenticated:
            session = current_session(request.session, user)
            if session is None:
                request.user = AnonymousUser()
            else:
                request.session = session
        return self.get_response(request)
