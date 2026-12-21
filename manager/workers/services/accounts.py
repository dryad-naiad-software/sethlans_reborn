# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Making the ``Account`` row of a person (UR-AC-1).

The migration and the first start make the rows. A person that has none
(``createsuperuser``) gets one while the user row is locked, so two
requests never make two. Worker agents never get one.
"""
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction

from .. import roles
from ..account_names import KEY_LENGTH, is_account_candidate, username_key
from ..models import Account
from ..refusals import Refusal
from .row_locks import lock_own_rows


def _own_key(user) -> str:
    """``<key>~<pk>``: unique by the pk (``~`` is never in a real name)."""
    suffix = f'~{user.pk}'
    return username_key(user.username)[:KEY_LENGTH - len(suffix)] + suffix


def _free_key(user) -> str:
    """The user's key; ``<key>~<pk>`` when another account already holds it."""
    key = username_key(user.username)
    if not Account.objects.filter(username_key=key).exclude(user_id=user.pk).exists():
        return key
    return _own_key(user)


def _create(locked):
    """The row, in a savepoint (a lost race on the key leaves the outer transaction usable).

    A clash with a user whose name differs only by case, signing in at once: the row is
    looked for again (the same user may have won it), else made once more with the pk key.
    """
    try:
        with transaction.atomic():
            return Account.objects.create(user=locked, username_key=_free_key(locked))
    except IntegrityError:
        account = Account.objects.filter(user_id=locked.pk).first()
        if account is not None:
            return account
    with transaction.atomic():
        return Account.objects.create(user=locked, username_key=_own_key(locked))


def ensure_account(user):
    """The user's ``Account``, made under the user row's lock when it is missing.

    Returns ``None`` for a worker agent's service user, a user without a usable
    password, and a non-staff user whose name starts with ``worker_`` (any case): they are not persons.
    """
    account = Account.objects.filter(user_id=user.pk).first()
    if account is not None:
        return account
    User = get_user_model()
    with transaction.atomic():
        locked = lock_own_rows(User.objects.filter(pk=user.pk)).first()
        if locked is None or hasattr(locked, 'worker_profile') or not is_account_candidate(locked):
            return None
        account = Account.objects.filter(user_id=locked.pk).first()
        if account is None:
            account = _create(locked)
    return account


def lock_active_person(user):
    """Lock the caller's user row and return it, or raise 403 ``account_inactive`` (UR-OW-1).

    A project is created owned by a person who is still an active person when
    the row is written: a deactivated or demoted account cannot slip one in.
    Call inside ``transaction.atomic()``; the lock is the first one taken.
    """
    locked = lock_own_rows(get_user_model().objects.filter(pk=getattr(user, 'pk', None))).first()
    if locked is None or not roles.is_person(locked):
        raise Refusal(403, 'account_inactive', "This account cannot create projects.")
    return locked


def ensure_all_accounts() -> int:
    """First start: an ``Account`` for every user that is not a worker's and has none. Returns how many were made."""
    User = get_user_model()
    missing = User.objects.filter(account__isnull=True, worker_profile__isnull=True).order_by('pk')
    made = 0
    for pk in list(missing.values_list('pk', flat=True)):
        user = User.objects.filter(pk=pk).first()
        if user is not None and ensure_account(user) is not None:
            made += 1
    return made
