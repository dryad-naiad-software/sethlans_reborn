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
same transaction.
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.views.decorators.debug import sensitive_variables

from ..models import Account
from ..refusals import Refusal
from .row_locks import lock_own_rows
from .sign_in import hash_matches

WRONG_TEXT = "The current password is wrong."
CHANGED_TEXT = "Your password was changed meanwhile. Sign in again."


@sensitive_variables('current', 'new')
def change_own_password(user, current: str, new: str) -> str:
    """Change ``user``'s password; returns the new stored hash.

    Raises:
        Refusal: 400 ``wrong_password``; 409 ``password_changed``.
    """
    stored = user.password
    if not hash_matches(current, stored):
        raise Refusal(400, 'wrong_password', WRONG_TEXT)
    new_hash = make_password(new)
    User = get_user_model()
    with transaction.atomic():
        if lock_own_rows(User.objects.filter(pk=user.pk)).first() is None:
            raise Refusal(409, 'password_changed', CHANGED_TEXT)
        written = User.objects.filter(pk=user.pk, is_active=True, password=stored).update(password=new_hash)
        if not written:
            raise Refusal(409, 'password_changed', CHANGED_TEXT)
        Account.objects.filter(user_id=user.pk).update(must_change_password=False)
    return new_hash
