# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A person's own password change (UR-SI-4).

Verifying and hashing run before any transaction, so no lock is held for
the slow part. The transaction then locks the user row, writes only
``password`` and only when the stored hash is still the one that was
verified and the account is still active (else 409: an admin reset or a
second change got in first), and clears ``must_change_password`` in the
same transaction. The session that asked goes on under a new key, also
written there; every other session ends with the old password. So do the
remembered computers, and the counts of wrong phone codes start again.
"""
from django.contrib.auth import HASH_SESSION_KEY, get_user_model
from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.views.decorators.debug import sensitive_variables

from ..models import Account, KnownComputer
from ..refusals import Refusal
from . import login_limits
from .row_locks import lock_own_rows
from .second_step import own_session
from .sign_in import hash_matches

WRONG_TEXT = "The current password is wrong."
CHANGED_TEXT = "Your password was changed meanwhile. Sign in again."


@sensitive_variables('current', 'new')
def change_own_password(user, current: str, new: str, session_key):
    """Change ``user``'s password; returns the session to go on with.

    Once this returns, the caller makes it the session of Django's own request, so the browser gets its key.

    Raises:
        Refusal: 400 ``wrong_password``; 409 ``password_changed``; 409 ``second_step_changed``, also when
            the session of ``session_key`` was ended meanwhile.
    """
    stored = user.password
    if not hash_matches(current, stored):
        raise Refusal(400, 'wrong_password', WRONG_TEXT)
    new_hash = make_password(new)
    User = get_user_model()
    with transaction.atomic():
        locked = lock_own_rows(User.objects.filter(pk=user.pk)).first()
        written = User.objects.filter(pk=user.pk, is_active=True, password=stored).update(password=new_hash)
        if locked is None or not written:
            raise Refusal(409, 'password_changed', CHANGED_TEXT)
        session = own_session.load_or_refuse(session_key, locked)
        locked.password = new_hash  # for the session's hash below
        Account.objects.filter(user_id=user.pk).update(must_change_password=False)
        KnownComputer.objects.filter(user_id=user.pk).delete()
        login_limits.forget_phone_codes(user.pk)
        own_session.write_with_new_key(session, **{HASH_SESSION_KEY: locked.get_session_auth_hash()})
    return session
