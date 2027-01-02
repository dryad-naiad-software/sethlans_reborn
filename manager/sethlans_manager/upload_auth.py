# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Who may send a large body (issue #270).

Waitress reads a whole body before Django runs, so its parser asks here
(``waitress_body_limits``, ``upload_channel``) from the request headers
alone, before a body above the small limit is read. It is a gate, not
the authorisation: Django still authenticates, checks CSRF and applies
permissions to every request that passes.

Accepted per path, the callers whose own view takes a body there:

* ``/api/jobs/...``: a worker's ``Authorization: Token``.
* ``/api/assets/...``, ``/api/sequence-submissions/``: a session cookie of
  a person with an ``X-CSRFToken`` header, or a client token
  (``Authorization: Bearer sbt_...``) whose kind may create there.

A path with no rule is refused, so a new large class needs a rule.

Two steps, on two threads. :func:`judge_headers` runs on Waitress's
network thread and uses the headers only: an anonymous or malformed
request is refused there, at no database cost, and a credential accepted
less than a minute ago (``upload_accepted``) passes. Anything else is a
:class:`Lookup`, which the gate thread (``upload_gate``, issue #592) runs
with :func:`run_lookup`, so a slow database never holds up the network
thread.

The credential is looked up in the database (one indexed query, or the
session and its user). A header-only check would not do: any client can
make up a header. The lookups run only for a body above the small limit.
Their time is capped (``upload_refusals.LookupBudget``; over it: 503 with
``Retry-After``), and a connection gets one refusal's worth of lookups
(``upload_channel``). They only read: a session is never flushed or
cycled here, unlike ``django.contrib.auth.get_user``, so no write can wait
on a lock; SQLite in WAL mode does not make a read wait for a writer. A
database error refuses the request (503).

Models are imported inside the functions: the module is loaded before
``django.setup()``, and by setup mode, which has no ``workers`` app.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module

from sethlans_manager.upload_accepted import AcceptedCredentials
from sethlans_manager.upload_refusals import (
    Forbidden, LookupBudget, OverBudget, ServiceUnavailable, too_busy, Unauthorized,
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
accepted = AcceptedCredentials()


@dataclass
class Lookup:
    """A credential to look up.

    ``find()`` reads the database: ``None`` when the credential is good for
    the path, else the error. ``key`` stands for the credential in
    :data:`accepted`; ``bearer``: a 401 names the ``Bearer`` scheme.
    """

    key: bytes
    find: Callable
    bearer: bool = False


def _unauthorized():
    return Unauthorized("Sign in or send a valid token to upload.")


def _forbidden():
    return Forbidden("These credentials cannot upload here.")


def _worker_token(key: str):
    """Good: the DRF token of an active worker account."""
    if len(key) > _WORKER_TOKEN_MAX_LENGTH:
        return _unauthorized()

    def find():
        from rest_framework.authtoken.models import Token

        found = Token.objects.filter(key=key, user__is_active=True, user__worker_profile__isnull=False).exists()
        return None if found else _unauthorized()

    return Lookup(accepted.key('worker', key), find)


def _client_token(token: str, scope):
    """Good: a live client token whose kind may act on *scope*."""
    from workers.services.client_pairing import TOKEN_MAX_LENGTH, TOKEN_PREFIX, hash_token

    if not token.startswith(TOKEN_PREFIX) or len(token) > TOKEN_MAX_LENGTH:
        return _unauthorized()

    def find():
        from workers.client_token_kinds import CLIENT_KIND_ACTIONS
        from workers.models import ClientToken

        row = (ClientToken.objects.select_related('user', 'user__account', 'user__worker_profile')
               .filter(key_hash=hash_token(token)).first())
        if row is None or not row.user.is_active:
            return _unauthorized()
        if scope not in CLIENT_KIND_ACTIONS.get(row.client_kind, ()):
            return _forbidden()
        return _person(row.user)

    return Lookup(accepted.key('client', *scope, token), find)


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
    session whose hash no longer matches is left for Django to flush. Then
    the check of ``middleware.session_mark``.
    """
    from django.conf import settings
    from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY, get_user_model, load_backend
    from django.utils.crypto import constant_time_compare
    from workers.services.second_step.session_mark import current_session

    backend_path = store.get(BACKEND_SESSION_KEY)
    if SESSION_KEY not in store or backend_path not in settings.AUTHENTICATION_BACKENDS:
        return None
    user = load_backend(backend_path).get_user(get_user_model()._meta.pk.to_python(store[SESSION_KEY]))
    stored = store.get(HASH_SESSION_KEY)
    if user is None or not stored:
        return None
    hashes = (user.get_session_auth_hash(), *user.get_session_auth_fallback_hash())
    if not any(constant_time_compare(stored, known) for known in hashes):
        return None
    return None if current_session(store, user) is None else user


def _session(headers):
    """Good: a signed-in person's session that also sends ``X-CSRFToken``."""
    from django.conf import settings
    from django.http.cookie import parse_cookie

    key = parse_cookie(headers.get('COOKIE', '')).get(settings.SESSION_COOKIE_NAME, '')
    if not key or len(key) > _SESSION_KEY_MAX_LENGTH:
        return _unauthorized()
    # A page of another site cannot set this header; Django checks its value later.
    if not headers.get('X_CSRFTOKEN'):
        return _forbidden()

    def find():
        user = _session_user(import_module(settings.SESSION_ENGINE).SessionStore(key))
        return _unauthorized() if user is None else _person(user)

    return Lookup(accepted.key('session', key), find)


def _judge(scope, headers):
    """The error the headers alone earn, or the :class:`Lookup` that decides."""
    keyword, _, value = headers.get('AUTHORIZATION', '').strip().partition(' ')
    keyword, value = keyword.lower(), value.strip()
    if scope is None:
        return _worker_token(value) if keyword == 'token' and value else _unauthorized()
    if keyword == 'bearer':
        return _client_token(value, scope)
    if keyword == 'token':
        return _forbidden()
    return _session(headers)


def judge_headers(path: str, headers: dict):
    """``(error, lookup)`` for a large body to *path*, from its headers alone.

    An error to answer now, or a :class:`Lookup` that decides, or
    ``(None, None)``: the credential was accepted a moment ago. Runs on the
    network thread; no database, never raises.

    :param path: the decoded request path.
    :param headers: the parser's headers (``AUTHORIZATION``, ``COOKIE``, ``X_CSRFTOKEN``).
    """
    for prefix, scope in _PATH_SCOPES:
        if path.startswith(prefix):
            break
    else:
        return _unauthorized(), None
    bearer = headers.get('AUTHORIZATION', '').strip().lower().startswith('bearer')
    try:
        verdict = _judge(scope, headers)
        if not isinstance(verdict, Lookup):
            return _challenge(verdict, bearer), None
        if accepted.has(verdict.key):
            return None, None
    except Exception:  # noqa: BLE001 - fail closed; an error here must not end the network loop
        return _unavailable(), None
    verdict.bearer = bearer
    return None, verdict


def _challenge(error, bearer: bool):
    if bearer and isinstance(error, Unauthorized):
        error.extra_headers.append(('WWW-Authenticate', 'Bearer'))
    return error


def _unavailable():
    logger.exception("The credentials of an upload could not be checked")
    return ServiceUnavailable("The credentials could not be checked.")


def _look_up(lookup: Lookup):
    # Several requests with one credential may have waited together.
    if accepted.has(lookup.key):
        return None
    asked_at = accepted.clock()
    try:
        with budget.charge():
            error = lookup.find()
    except OverBudget:
        return too_busy()
    if error is None:
        accepted.add(lookup.key, asked_at)
    return _challenge(error, lookup.bearer)


def run_lookup(lookup: Lookup):
    """``None`` when *lookup* finds a good credential, else the Waitress error to answer.

    Runs on the gate thread, with the connection handling Django gives a
    request; never raises.
    """
    from django.db import close_old_connections

    try:
        close_old_connections()
        return _look_up(lookup)
    except Exception:  # noqa: BLE001 - fail closed
        return _unavailable()
    finally:
        try:
            close_old_connections()
        except Exception:  # noqa: BLE001 - the answer is already decided
            logger.exception("The database connection of an upload check could not be closed")


def close_connections() -> None:
    """Close the calling thread's database connections: the gate thread ends."""
    from django.db import connections

    try:
        connections.close_all()
    except Exception:  # noqa: BLE001 - the thread is ending
        logger.exception("The database connection of the upload check could not be closed")
