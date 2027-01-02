# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The alerts about a person's account.

"Asks for an account", for a pending sign-up (UR-WEB-5, UR-SI-5): raised in the sign-up
transaction when the new account is pending; marked acknowledged when the account is
approved, rejected, deleted or removed as an old pending one, so the bell stops counting
it. The text names no machine.

"Many wrong codes": somebody who knows the password keeps trying phone codes.
"""
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from ..constants_worker import NotificationKind
from ..models import Notification
from .row_locks import lock_own_rows


def raise_signup_pending(user) -> None:
    """Record "<username> asks for an account", linked to the users page; the name is copied."""
    Notification.objects.create(
        kind=NotificationKind.USER_PENDING,
        message=f'{user.username} asks for an account',
        user_name=user.username, link='/users', user=user,
    )


def clear_signup_alerts(user_ids) -> int:
    """Acknowledge the open sign-up alerts of these users; returns how many changed."""
    return Notification.objects.filter(
        user_id__in=list(user_ids), kind=NotificationKind.USER_PENDING, acknowledged_at__isnull=True,
    ).update(acknowledged_at=timezone.now())


def raise_sign_in_guessing(user_pk: int) -> None:
    """Tell the admins that an account gets many wrong phone codes; at most one open alert per account.

    In a transaction of its own, under the user's row lock, so of two tries at once one writes it. Call it with
    no transaction open: the refusal that follows must not take the alert back. Nothing for a deleted user.
    """
    with transaction.atomic():
        user = lock_own_rows(get_user_model().objects.filter(pk=user_pk)).first()
        open_alerts = Notification.objects.filter(
            user_id=user_pk, kind=NotificationKind.SIGN_IN_GUESSING, acknowledged_at__isnull=True)
        if user is None or open_alerts.exists():
            return
        Notification.objects.create(
            kind=NotificationKind.SIGN_IN_GUESSING,
            message=f'{user.username}: many wrong codes after the right password. '
                    'If that was not them, give them a new password.',
            user_name=user.username, link='/users', user=user,
        )
