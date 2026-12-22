# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The "asks for an account" alert of a pending sign-up (UR-WEB-5, UR-SI-5).

Raised in the sign-up transaction when the new account is pending; marked
acknowledged when the account is approved, rejected, deleted or removed as an old
pending one, so the bell stops counting it. The text names no machine.
"""
from django.utils import timezone

from ..constants_worker import NotificationKind
from ..models import Notification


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
