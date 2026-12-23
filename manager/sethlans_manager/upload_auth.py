# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Who may send a large body (issue #270).

Waitress reads a whole body before Django runs, so the parser hook of
``waitress_body_limits`` asks :func:`refusal` from the request headers
alone, before a body above the small limit is read. It is a gate, not
the authorisation: Django still authenticates, checks CSRF and applies
permissions to every request that passes.

Accepted per path, the callers whose own view takes a body there:

* ``/api/jobs/...``: a worker's ``Authorization: Token``.
* ``/api/assets/...``, ``/api/sequence-submissions/``: a session cookie of
  a person with an ``X-CSRFToken`` header, or a client token
  (``Authorization: Bearer sbt_...``) whose kind may create there.

A path with no rule is refused, so a new large class needs a rule.

The credential is looked up in the database (one indexed query, or the
session and its user), on Waitress's network thread. A header-only check
would not do: any client can make up a header. The queries run only for
a body above the small limit, and only when the headers carry something
shaped like a credential, so an anonymous request costs none. Their time
is capped (``upload_refusals.LookupBudget``; over it: 503 with
``Retry-After``), and a connection gets one refusal's worth of lookups
(``waitress_body_limits``). They only read: a session is never flushed or
cycled here, unlike ``django.contrib.auth.get_user``, so no write can wait
on a lock; SQLite in WAL mode does not make a read wait for a writer. A
database error refuses the request (503).

Models are imported inside the functions: the module is loaded before
``django.setup()``, and by setup mode, which has no ``workers`` app.
"""

from __future__ import annotations

import logging
from importlib import import_module

from sethlans_manager.upload_refusals import (
    Forbidden, LookupBudget, OverBudget, ServiceUnavailable, Unauthorized,
)

logger = logging.getLogger(__name__)

# Path prefix -> the client token scope that may send there; ``None``: workers only.
_PATH_SCOPES = (
    ('/api/jobs/', None),
    ('/api/assets/', ('asset', 'create')),
    ('/api/sequence-submissions/', ('sequence-submission', 'create')),
)
_WORKER_TOKEN_MAX_LENGTH = 40
_SESSION_KEY_MAX_LENGTH = 40


budget = LookupBudget()


def _unauthorized():
    return Unauthorized("Sign in or send a valid token to upload.")


def _forbidden():
    return Forbidden("These credentials cannot upload here.")


def _worker_token(key: str):
    """``None`` when *key* is the DRF token of an active worker account."""
    from rest_framework.authtoken.models import Token

    if len(key) > _WORKER_TOKEN_MAX_LENGTH:
        return _unauthorized()
    with budget.charge():
        found = Token.objects.filter(key=key, user__is_active=True, user__worker_profile__isnull=False).exists()
    return None if found else _unauthorized()


def _client_token(token: str, scope):
    """``None`` when *token* is a live client token whose kind may act on *scope*."""
    from workers.client_token_kinds import CLIENT_KIND_ACTIONS
    from workers.models import ClientToken
    from workers.services.client_pairing import TOKEN_MAX_LENGTH, TOKEN_PREFIX, hash_token

    if not token.startswith(TOKEN_PREFIX) or len(token) > TOKEN_MAX_LENGTH:
        return _unauthorized()
    with budget.charge():
        row = (ClientToken.objects.select_related('user', 'user__account', 'user__worker_profile')
               .filter(key_hash=hash_token(token)).first())
        if row is None or not row.user.is_active:
            return _unauthorized()
        if scope not in CLIENT_KIND_ACTIONS.get(row.client_kind, ()):
            return _forbidden()
        return _person(row.user)


def _person(user):
    """``None`` for a person who does not have to change their password first."""
    from workers import roles

    account = getattr(user, 'account', None)
    if not roles.is_person(user) or (account is not None and account.must_change_password):
        return _forbidden()
    return None


def _session_user(store):
    """The user of a live session, or ``None``; reads only.

    The checks of ``django.contrib.auth.get_user`` without its writes: a
    session whose hash no longer matches is left for Django to flush.
    """
    from django.conf import settings
    from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY, get_user_model, load_backend
    from django.utils.crypto import constant_time_compare

    data = store.load()
    backend_path = data.get(BACKEND_SESSION_KEY)
    if SESSION_KEY not in data or backend_path not in settings.AUTHENTICATION_BACKENDS:
        return None
    user = load_backend(backend_path).get_user(get_user_model()._meta.pk.to_python(data[SESSION_KEY]))
    stored = data.get(HASH_SESSION_KEY)
    if user is None or not stored:
        return None
    if constant_time_compare(stored, user.get_session_auth_hash()):
        return user
    fallbacks = user.get_session_auth_fallback_hash()
    return user if any(constant_time_compare(stored, fallback) for fallback in fallbacks) else None


def _session(headers):
    """``None`` for a signed-in person's session that also sends ``X-CSRFToken``."""
    from django.conf import settings
    from django.http.cookie import parse_cookie

    key = parse_cookie(headers.get('COOKIE', '')).get(settings.SESSION_COOKIE_NAME, '')
    if not key or len(key) > _SESSION_KEY_MAX_LENGTH:
        return _unauthorized()
    # A page of another site cannot set this header; Django checks its value later.
    if not headers.get('X_CSRFTOKEN'):
        return _forbidden()
    store = import_module(settings.SESSION_ENGINE).SessionStore(key)
    with budget.charge():
        user = _session_user(store)
        return _unauthorized() if user is None else _person(user)


def _judge(scope, headers):
    keyword, _, value = headers.get('AUTHORIZATION', '').strip().partition(' ')
    keyword, value = keyword.lower(), value.strip()
    if scope is None:
        return _worker_token(value) if keyword == 'token' and value else _unauthorized()
    if keyword == 'bearer':
        return _client_token(value, scope)
    if keyword == 'token':
        return _forbidden()
    return _session(headers)


def refusal(path: str, headers: dict):
    """``None`` when the sender of *headers* may send a large body to *path*,
    else the Waitress error to answer.

    :param path: the decoded request path.
    :param headers: the parser's headers (``AUTHORIZATION``, ``COOKIE``, ``X_CSRFTOKEN``).
    """
    for prefix, scope in _PATH_SCOPES:
        if path.startswith(prefix):
            break
    else:
        return _unauthorized()
    try:
        error = _judge(scope, headers)
    except OverBudget:
        return ServiceUnavailable("Too many uploads to check just now. Try again.", [('Retry-After', '1')])
    except Exception:  # noqa: BLE001 - fail closed; an error here must not end the network loop
        return _unavailable()
    if isinstance(error, Unauthorized) and headers.get('AUTHORIZATION', '').strip().lower().startswith('bearer'):
        error.extra_headers.append(('WWW-Authenticate', 'Bearer'))
    return error


def _unavailable():
    logger.exception("The credentials of an upload could not be checked")
    return ServiceUnavailable("The credentials could not be checked.")


def check_on_network_thread(path: str, headers: dict):
    """:func:`refusal` with the connection handling Django gives a request; never raises."""
    from django.db import close_old_connections

    try:
        close_old_connections()
        return refusal(path, headers)
    except Exception:  # noqa: BLE001 - as above
        return _unavailable()
    finally:
        try:
            close_old_connections()
        except Exception:  # noqa: BLE001 - the answer is already decided
            logger.exception("The database connection of an upload check could not be closed")
