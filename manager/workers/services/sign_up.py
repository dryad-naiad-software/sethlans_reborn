# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Signing up (UR-SI-5).

``sign_up`` runs after the address limit and the password hash: one transaction
locks the ``ManagerSettings`` row (first in the lock order), reads both settings,
checks the caps and inserts the user and its ``Account``. Every limit answers 429
with its own code; a taken name is a field error.
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from shared.address_key import address_key

from ..account_names import username_key
from ..models import Account, AccountApproval, ManagerSettings
from ..refusals import Refusal
from . import signup_limits as limits
from .row_locks import lock_own_rows
from .user_alerts import clear_signup_alerts, raise_signup_pending

PENDING_LIFETIME = timedelta(days=30)
TAKEN_TEXT = "That username is taken."
OFF_TEXT = "Signing up is not available."
ADDRESS_ATTEMPTS_TEXT = "Too many attempts from this address. Try again later."
ADDRESS_ACCOUNTS_TEXT = "Too many accounts were made from this address. Try again later."
FARM_TEXT = "Too many accounts were made lately. Try again later."
PENDING_FULL_TEXT = "Too many sign-ups are waiting for approval. Try again later."


def settings_row() -> ManagerSettings:
    """The settings row, read without a lock."""
    return ManagerSettings.objects.get(pk=1)


def username_taken(username: str) -> bool:
    """Whether the name is taken, by an account key or by any user whatever the case."""
    User = get_user_model()
    return (Account.objects.filter(username_key=username_key(username)).exists()
            or User.objects.filter(username__iexact=username).exists())


def count_attempt(address: str) -> None:
    """Count one sign-up attempt of this address; 429 over 30 an hour."""
    if limits.attempts_by_address.check_and_record(address_key(address)):
        raise Refusal(429, 'too_many_attempts', ADDRESS_ATTEMPTS_TEXT)


def _check_caps(key: str, pending: bool) -> None:
    if limits.accounts_by_address.is_rate_limited(key):
        raise Refusal(429, 'too_many_accounts_from_address', ADDRESS_ACCOUNTS_TEXT)
    if limits.accounts_on_farm.is_rate_limited(limits.FARM_KEY):
        raise Refusal(429, 'too_many_accounts', FARM_TEXT)
    if pending and Account.objects.filter(approval=AccountApproval.PENDING).count() >= limits.MAX_PENDING:
        raise Refusal(429, 'too_many_pending', PENDING_FULL_TEXT)


def remove_stale_pending() -> int:
    """Remove the pending accounts older than 30 days; returns how many users went.

    The stale users are locked first (one statement, pk order, the lock order of every
    account write); only the ones still pending and stale under the locks are deleted, so an
    account approved meanwhile stays.
    """
    cutoff = timezone.now() - PENDING_LIFETIME
    User = get_user_model()
    stale = {'account__approval': AccountApproval.PENDING, 'account__created_at__lt': cutoff}
    ids = list(User.objects.filter(**stale).order_by('pk').values_list('pk', flat=True))
    if not ids:
        return 0
    list(lock_own_rows(User.objects.filter(pk__in=ids).order_by('pk')))
    still = list(lock_own_rows(Account.objects.filter(
        user_id__in=ids, approval=AccountApproval.PENDING, created_at__lt=cutoff).order_by('user_id'),
    ).values_list('user_id', flat=True))
    clear_signup_alerts(still)
    return User.objects.filter(pk__in=still).delete()[1].get(User._meta.label, 0)


def sign_up(address: str, username: str, password_hash: str, email: str) -> str:
    """Make the account; returns ``'pending'`` or ``'active'``.

    Raises:
        Refusal: 404 ``signup_off``, sign-up was turned off meanwhile.
        Refusal: 429, a cap is reached.
        ValidationError: the name is taken.
    """
    key = address_key(address)
    User = get_user_model()
    with transaction.atomic():
        row = lock_own_rows(ManagerSettings.objects.filter(pk=1)).get()
        if not row.signup_enabled:
            raise Refusal(404, 'signup_off', OFF_TEXT)
        if username_taken(username):
            raise ValidationError({'username': [TAKEN_TEXT]})
        pending = row.signup_needs_approval
        remove_stale_pending()
        _check_caps(key, pending)
        try:
            with transaction.atomic():
                user = User(username=username, email=email, password=password_hash, is_active=not pending)
                user.save()
                Account.objects.create(
                    user=user, username_key=username_key(username),
                    approval=AccountApproval.PENDING if pending else AccountApproval.APPROVED,
                    approved_at=None if pending else timezone.now())
                if pending:
                    raise_signup_pending(user)
        except IntegrityError:
            raise ValidationError({'username': [TAKEN_TEXT]}) from None
        limits.accounts_by_address.record_attempt(key)
        limits.accounts_on_farm.record_attempt(limits.FARM_KEY)
    return 'pending' if pending else 'active'
