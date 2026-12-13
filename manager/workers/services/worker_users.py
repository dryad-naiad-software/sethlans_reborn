# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The user row that backs a worker agent (worker management WM-NM-2, WM-ID-3).

A leaf module: enrollment, auto-enroll and Remove use it; ``views/_helpers``
re-exports both names for the callers that import them from there.
"""

import logging

from django.db import IntegrityError

logger = logging.getLogger(__name__)


def _is_reusable_worker_user(user, worker_pk) -> bool:
    """Return True if a pre-existing *user* may back the worker with pk *worker_pk*.

    *worker_pk* is ``None`` for a worker that has no row yet.

    Only an account that looks like one enrollment created is reused:
    not staff, not superuser, no usable password, and not already
    linked to a different worker (compared by pk: the hostname is only
    information and no longer unique, WM-NM-2).  Anything else (an operator account
    that happens to be called ``worker_<hostname>``, say) must never be
    handed a worker token, or the enrolling party would hold a staff
    credential (issue #220).
    """
    if user.is_staff or user.is_superuser or user.has_usable_password():
        return False
    profile = getattr(user, 'worker_profile', None)
    return profile is None or profile.pk == worker_pk


def get_or_create_worker_user(User, username, worker_pk=None):
    """Create or fetch the ``User`` row that backs a worker agent.

    Tries ``username`` first, then ``username_1`` ... ``username_9``.
    A candidate is skipped when creating it races another enrollment
    (``IntegrityError``) or when it already exists but is not a
    reusable worker account (see ``_is_reusable_worker_user``).  So
    enrolling hostname ``X`` while an operator account ``worker_X``
    exists gives the worker ``worker_X_1`` instead; re-enrolling ``X``
    later reuses ``worker_X_1``, because it is linked to that worker
    (*worker_pk*, ``None`` for a worker without a row).

    Returns ``None`` if all ten candidates are unusable; callers treat
    that as a 500.
    """
    for attempt in range(10):
        candidate = (
            username if attempt == 0
            else f"{username}_{attempt}"
        )
        try:
            user, created = User.objects.get_or_create(
                username=candidate,
                defaults={"is_staff": False, "is_active": True},
            )
        except IntegrityError:
            continue
        if created:
            user.set_unusable_password()
            user.save()
            return user
        if _is_reusable_worker_user(user, worker_pk):
            return user
        logger.warning(
            "Not reusing existing user '%s' for worker id=%s: it is "
            "staff/superuser, has a password, or belongs to another "
            "worker.",
            candidate, worker_pk,
        )
    logger.error(
        "Failed to create user for worker id=%s after 10 attempts.",
        worker_pk,
    )
    return None
