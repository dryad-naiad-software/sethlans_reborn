# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The one lock step of every account write (UR-MG-4).

``lock_accounts`` locks, in one statement and in ascending pk order, the active
admins, the acting admin and the target; workers' service users are left out by
``NOT EXISTS``. Every rule is then decided from the locked rows, so a demotion
that commits first is seen by the delete that waited for it. Call it first inside
``transaction.atomic()``.
"""
from dataclasses import dataclass
from typing import Optional

from django.contrib.auth import get_user_model
from django.db.models import Exists, OuterRef, Q

from ..models import Worker
from ..refusals import Refusal
from .row_locks import lock_own_rows

NOT_ADMIN_TEXT = "You are no longer an administrator."
NOT_FOUND_TEXT = "There is no such account."
LAST_ADMIN_TEXT = "This is the last administrator. Make another one first."
SELF_TEXT = "You cannot do that to your own account."


@dataclass(frozen=True)
class LockedAccounts:
    """The rows locked for one write: the acting admin, the target (if any), and how many active admins there are."""
    acting: object
    target: Optional[object]
    admin_count: int


def _is_active_admin(user) -> bool:
    return user.is_staff and user.is_active


def lock_accounts(acting, target_pk=None) -> LockedAccounts:
    """Lock the accounts and check who is still who.

    Raises:
        Refusal: 403 ``not_admin`` (the acting user is no longer an admin); 404 ``not_found`` (the target is gone,
            or is a worker's service user).
    """
    wanted = {acting.pk}
    if target_pk is not None and target_pk < 2 ** 63:  # a larger pk from the URL is no row, not a database error (#650)
        wanted.add(target_pk)
    rows = lock_own_rows(
        get_user_model().objects.filter(Q(is_staff=True, is_active=True) | Q(pk__in=wanted))
        .filter(~Exists(Worker.objects.filter(user_id=OuterRef('pk')))).order_by('pk'))
    by_pk = {row.pk: row for row in rows}
    me = by_pk.get(acting.pk)
    if me is None or not _is_active_admin(me):
        raise Refusal(403, 'not_admin', NOT_ADMIN_TEXT)
    target = None
    if target_pk is not None:
        target = by_pk.get(target_pk)
        if target is None:
            raise Refusal(404, 'not_found', NOT_FOUND_TEXT)
    return LockedAccounts(me, target, sum(1 for row in by_pk.values() if _is_active_admin(row)))


def lock_acting(acting) -> None:
    """Lock the acting admin's own row; for a write that names them on a Worker row (#900).

    Call it before the Worker row is locked or written. The account delete locks User rows, then the Worker
    rows that name the user; naming an admin needs their User row (the foreign key), so without this the two
    take the same rows in opposite order.

    Raises:
        Refusal: 403 ``not_admin`` (the acting user is gone or no longer an admin).
    """
    me = lock_own_rows(get_user_model().objects.filter(pk=acting.pk)).first()
    if me is None or not _is_active_admin(me):
        raise Refusal(403, 'not_admin', NOT_ADMIN_TEXT)


def refuse_loss(locked: LockedAccounts) -> None:
    """For a demotion, deactivation or deletion of the target: 409 for the last admin, and for oneself."""
    target = locked.target
    if _is_active_admin(target) and locked.admin_count <= 1:
        raise Refusal(409, 'last_admin', LAST_ADMIN_TEXT)
    if target.pk == locked.acting.pk:
        raise Refusal(409, 'cannot_change_self', SELF_TEXT)
