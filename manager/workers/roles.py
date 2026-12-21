# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Who is who (UR-AC-2). This module is the only judge.

Worker agents are Django users too (``worker_profile``, an unusable
password), so "not staff" never means "a person" and "staff" never means
"admin": every role check in the manager goes through these two functions.
"""

from django.core.exceptions import ObjectDoesNotExist

from .models.accounts import AccountApproval


def _is_worker_user(user) -> bool:
    return hasattr(user, 'worker_profile')


def is_admin(user) -> bool:
    """An active staff user that is not a worker's service account."""
    return bool(
        user is not None
        and getattr(user, 'is_active', False)
        and getattr(user, 'is_staff', False)
        and not _is_worker_user(user)
    )


def is_person(user) -> bool:
    """An admin, or an active user with an approved account that is not a worker's."""
    if is_admin(user):
        return True
    if user is None or not getattr(user, 'is_active', False) or _is_worker_user(user):
        return False
    try:
        account = user.account
    except (ObjectDoesNotExist, AttributeError):
        return False
    return account.approval == AccountApproval.APPROVED


def may_send_unreal(user) -> bool:
    """Whether ``user`` may send Unreal work (UR-DO-4): an admin, or a person with the ticked account.

    The one place that reads the tick; the views call it through ``unreal_gate``.
    """
    if is_admin(user):
        return True
    if not is_person(user):
        return False
    return bool(user.account.may_send_unreal)


def sees_machines(user) -> bool:
    """Whether ``user`` may be told about machines (UR-OW-7): an admin, or a worker agent.

    Anyone else (a person who is not an admin, an anonymous caller) is never shown a machine's name,
    hostname or card.
    """
    return is_admin(user) or _is_worker_user(user)
