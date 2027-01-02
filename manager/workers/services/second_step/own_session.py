# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Changing the session of the person who is signed in, in the transaction that changes the account.

Lock the user's row first, then load the session again here (``lock_signed_in`` does both):
what the request read at its start decides nothing. Change the store this returns, then write it once: ``write`` keeps the
session's key and end, ``write_with_new_key`` gives it a new key.

Every caller leaves ``request.session`` alone, on success and on a refusal. Otherwise
Django's middleware would save the old copy over the new one, or answer 400 itself when
the session is gone. Only after ``write_with_new_key``, and after the commit, the store
becomes the request's session, so the browser is told the new key.
"""
from importlib import import_module

from django.conf import settings
from django.contrib.auth import HASH_SESSION_KEY, SESSION_KEY, get_user_model
from django.utils.crypto import constant_time_compare

from ...refusals import Refusal
from ..row_locks import lock_own_rows
from .session_mark import session_fits

CHANGED_CODE = 'second_step_changed'
CHANGED_TEXT = "The phone code was changed somewhere else. Load the page again."
PASSWORD_CHANGED_TEXT = "Your password was changed meanwhile. Sign in again."
INACTIVE_TEXT = "This account is no longer active."


def changed() -> Refusal:
    """409: the account or this session was changed since the request began."""
    return Refusal(409, CHANGED_CODE, CHANGED_TEXT)


def password_changed() -> Refusal:
    """409: the stored password is no longer the one that was checked before the transaction."""
    return Refusal(409, 'password_changed', PASSWORD_CHANGED_TEXT)


def load_live(session_key, locked_user):
    """The session as stored now, when it still signs in ``locked_user``; else ``None``.

    ``locked_user`` is the user read after the lock, without its account joined: PostgreSQL gives a joined
    account as it was before the wait. ``None``: signed out, or made with another password or another
    state of the second step.
    """
    store = import_module(settings.SESSION_ENGINE).SessionStore(session_key)
    live = (store.get(SESSION_KEY) == str(locked_user.pk)
            and constant_time_compare(store.get(HASH_SESSION_KEY, ''), locked_user.get_session_auth_hash())
            and session_fits(store, locked_user))
    return store if live else None


def load_or_refuse(session_key, locked_user):
    """:func:`load_live`, or 409 ``second_step_changed``."""
    store = load_live(session_key, locked_user)
    if store is None:
        raise changed()
    return store


def lock_signed_in(user_pk, session_key, checked_password=None):
    """Lock the user's row, then check the account and the session; returns ``(locked user, session store)``.

    Call it first in the transaction. ``checked_password``: the stored hash a typed password was compared with
    before. Raises 403 ``account_inactive``, 409 ``password_changed`` or 409 ``second_step_changed``.
    """
    locked = lock_own_rows(get_user_model().objects.filter(pk=user_pk)).first()
    if locked is None or not locked.is_active:
        raise Refusal(403, 'account_inactive', INACTIVE_TEXT)
    if checked_password is not None and locked.password != checked_password:
        raise password_changed()
    return locked, load_or_refuse(session_key, locked)


def write(store) -> None:
    """Write the changed ``store`` under its present key; its end stays where it was.

    Not ``store.save()``, which would move the end to a full session from now. Raises the 409 when the
    session was ended meanwhile, so the caller's transaction rolls back.
    """
    row = store.model.objects.filter(session_key=store.session_key)
    if not row.update(session_data=store.encode(dict(store.items()))):
        raise changed()


def write_with_new_key(store, **changes) -> None:
    """Move the session to a new key with ``changes`` in it; the old key is worth nothing once this is committed."""
    store.cycle_key()
    store.update(changes)
    store.save()
