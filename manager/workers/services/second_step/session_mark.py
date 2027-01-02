# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The mark that ties a session to the state of its account's second step.

The account gets a new random mark whenever the second step is turned on, replaced or
turned off, and a session keeps the mark it was made with. A session with another mark
counts as signed out: one made with the password alone ends when the second step is
turned on, and that of a lost phone ends when an admin turns it off.
"""
import secrets

from django.contrib.auth import get_user_model

from ...models import Account
from ..accounts import ensure_account

SESSION_MARK_KEY = 'second_step_mark'


def mark_of(user) -> str:
    """The account's mark as loaded with ``user``; ``''`` when it has none or there is no account."""
    account = getattr(user, 'account', None)
    return '' if account is None else account.session_mark


def session_fits(session, user) -> bool:
    """Whether the session (or its decoded data) carries the account's mark; a missing one is ``''``."""
    return session.get(SESSION_MARK_KEY, '') == mark_of(user)


def renew(user_pk: int) -> str:
    """Give the account a new mark and return it; every session that carries the old one is over.

    Call it in a transaction, under the user's row lock.
    """
    mark = secrets.token_hex(8)
    row = Account.objects.filter(user_id=user_pk)
    if not row.update(session_mark=mark):
        # A person made outside the web app may have no account row yet. Without one no session would end.
        ensure_account(get_user_model().objects.get(pk=user_pk))
        if not row.update(session_mark=mark):
            raise RuntimeError(f'User id={user_pk} has no account row, so its sessions cannot be ended.')
    return mark
