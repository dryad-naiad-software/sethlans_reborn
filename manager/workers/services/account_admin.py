# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What an admin does to accounts (UR-MG-2 to UR-MG-5).

Every write starts with ``lock_accounts`` (UR-MG-4) inside one transaction, and decides
from the locked rows. Passwords are hashed by the caller, before any lock is taken.
"""
import logging

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError, Q
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from ..account_names import username_key
from ..models import Account, AccountApproval, ClientPairingCode, ClientToken, KnownComputer, Worker
from ..refusals import Refusal
from . import login_limits
from .account_locks import NOT_FOUND_TEXT, lock_accounts, refuse_loss
from .account_projects import move_projects
from .accounts import ensure_account
from .row_locks import lock_own_rows
from .second_step import state
from .sign_up import TAKEN_TEXT, username_taken
from .user_alerts import clear_signup_alerts

logger = logging.getLogger(__name__)

PENDING_TEXT = "This account is waiting for approval. Accept or refuse it first."
NOT_PENDING_TEXT = "This account is not waiting for approval."
IN_USE_TEXT = "This account still owns something that cannot be moved."
OWN_PASSWORD_TEXT = "Change your own password on the Account page, with your current one."
OWN_SECOND_STEP_TEXT = "Turn off your own phone code on the Account page."


def _account_of(user) -> Account:
    account = Account.objects.filter(user_id=user.pk).first() or ensure_account(user)
    if account is None:
        raise Refusal(404, 'not_found', NOT_FOUND_TEXT)
    return account


def _drop_unused_codes(user_id) -> None:
    ClientPairingCode.objects.filter(user_id=user_id, used_at__isnull=True).delete()


def _forget_computers(user_id) -> None:
    KnownComputer.objects.filter(user_id=user_id).delete()


def create_user(acting, data: dict, password_hash: str):
    """Make an approved account that must change its password at the next sign in (UR-MG-2)."""
    User = get_user_model()
    admin = data['is_admin']
    try:
        with transaction.atomic():
            lock_accounts(acting)
            if username_taken(data['username']):
                raise ValidationError({'username': [TAKEN_TEXT]})
            with transaction.atomic():
                user = User(username=data['username'], email=data.get('email', ''), password=password_hash,
                            is_staff=admin, is_superuser=admin)
                user.save()
                Account.objects.create(
                    user=user, username_key=username_key(user.username), must_change_password=True,
                    may_send_unreal=data['may_send_unreal'], approved_at=timezone.now(), approved_by=acting)
    except IntegrityError:
        raise ValidationError({'username': [TAKEN_TEXT]}) from None
    return user


def _apply_role_and_state(locked, changes, user, fields) -> None:
    if 'is_admin' in changes and changes['is_admin'] != user.is_staff:
        if not changes['is_admin']:
            refuse_loss(locked)
        user.is_staff = user.is_superuser = changes['is_admin']
        fields += ['is_staff', 'is_superuser']
    if 'is_active' in changes and changes['is_active'] != user.is_active:
        if not changes['is_active']:
            refuse_loss(locked)
            _drop_unused_codes(user.pk)
            _forget_computers(user.pk)
        user.is_active = changes['is_active']
        fields.append('is_active')


def change_user(acting, pk, changes: dict):
    """Change the email, role, active flag or Unreal tick of one account (UR-MG-3)."""
    with transaction.atomic():
        locked = lock_accounts(acting, pk)
        user = locked.target
        account = _account_of(user)
        if account.approval == AccountApproval.PENDING:
            raise Refusal(409, 'account_pending', PENDING_TEXT)
        fields = []
        _apply_role_and_state(locked, changes, user, fields)
        if 'email' in changes:
            user.email = changes['email']
            fields.append('email')
        if fields:
            user.save(update_fields=fields)
        if 'may_send_unreal' in changes:
            Account.objects.filter(pk=account.pk).update(may_send_unreal=changes['may_send_unreal'])
    return user


def approve_user(acting, pk):
    """Let a pending account in; nothing changes for one that is approved already."""
    with transaction.atomic():
        locked = lock_accounts(acting, pk)
        user = locked.target
        account = _account_of(user)
        if account.approval == AccountApproval.PENDING:
            Account.objects.filter(pk=account.pk).update(
                approval=AccountApproval.APPROVED, approved_at=timezone.now(), approved_by=acting)
            user.is_active = True
            user.save(update_fields=['is_active'])
            clear_signup_alerts([user.pk])
    return user


def reject_user(acting, pk) -> None:
    """Delete an account that is still pending (409 otherwise)."""
    with transaction.atomic():
        locked = lock_accounts(acting, pk)
        if _account_of(locked.target).approval != AccountApproval.PENDING:
            raise Refusal(409, 'not_pending', NOT_PENDING_TEXT)
        clear_signup_alerts([locked.target.pk])
        locked.target.delete()


def reset_password(acting, pk, password_hash: str):
    """Set a new password the person must change; disconnect their computers. Never one's own: that needs the current one.

    The second step stays on, but every computer is asked for the code again, and wrong codes tried with the old
    password no longer count.
    """
    with transaction.atomic():
        locked = lock_accounts(acting, pk)
        user = locked.target
        if user.pk == locked.acting.pk:
            raise Refusal(409, 'cannot_change_self', OWN_PASSWORD_TEXT)
        account = _account_of(user)
        user.password = password_hash
        user.save(update_fields=['password'])
        Account.objects.filter(pk=account.pk).update(must_change_password=True)
        ClientToken.objects.filter(user_id=user.pk).delete()
        _drop_unused_codes(user.pk)
        _forget_computers(user.pk)
        login_limits.forget_phone_codes(user.pk)
    logger.info("Admin id=%s gave user id=%s a new password.", acting.pk, user.pk)
    return user


def turn_off_second_step(acting, pk) -> None:
    """Turn the second step of somebody who lost their phone off and end their sessions; the password stays.

    Never one's own: that needs the password and a code. Nothing changes when it is off already.
    """
    with transaction.atomic():
        locked = lock_accounts(acting, pk)
        if locked.target.pk == locked.acting.pk:
            raise Refusal(409, 'cannot_change_self', OWN_SECOND_STEP_TEXT)
        was_on = state.clear(locked.target.pk)
    if was_on:
        logger.info("Admin id=%s turned the phone code of user id=%s off.", acting.pk, pk)


def _clear_worker_marks(user_id) -> None:
    """Lock the workers that name the user, in pk order, and clear the marks (they stay accepted)."""
    named = Q(accepted_by_id=user_id) | Q(disabled_by_id=user_id)
    ids = list(lock_own_rows(Worker.objects.filter(named).order_by('pk')).values_list('pk', flat=True))
    Worker.objects.filter(pk__in=ids, accepted_by_id=user_id).update(accepted_by=None)
    Worker.objects.filter(pk__in=ids, disabled_by_id=user_id).update(disabled_by=None)


def delete_user(acting, pk) -> int:
    """Move the projects to the acting admin, clear the worker marks, delete the user; returns the project count."""
    with transaction.atomic():
        locked = lock_accounts(acting, pk)
        refuse_loss(locked)
        moved = move_projects(locked.target, acting)
        _clear_worker_marks(pk)
        clear_signup_alerts([pk])
        try:
            locked.target.delete()
        except ProtectedError:
            raise Refusal(409, 'in_use', IN_USE_TEXT) from None
    return moved
