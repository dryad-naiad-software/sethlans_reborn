# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The per-user scene limit (UR-DO-6).

``ManagerSettings.user_scene_limit_gb`` (null: no limit) caps the sum of ``scene_size`` over every asset in
the projects a user owns. A scene whose read failed counts; an upload in progress has no row, so it does not.
Admins are exempt. Three checks, each cheaper than the next:

1. :func:`check_early`, on ``Content-Length`` less the form overhead, before the body is parsed;
2. :func:`check_size`, on the file's real size, before the scene is read;
3. :func:`locked_for_insert`, the last: one short transaction that locks the caller's and the project
   owner's user rows (one statement, pk order, before any Project lock), reads the project again, sums,
   and lets the caller insert inside it. It runs with no limit set too, so the lock order is always the same.

The refusal is a coded 400, ``scene_limit``. Nothing slow runs under the lock.
"""
from contextlib import contextmanager

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Sum

from .. import roles
from ..models import Asset, ManagerSettings, Project
from ..refusals import Refusal
from .row_locks import lock_own_rows

BYTES_PER_GB = 1024 ** 3
# The multipart boundaries, the other form fields and the file's own part headers; the early check takes
# this much off ``Content-Length``, so it never refuses an upload the later checks would let through.
FORM_OVERHEAD = 64 * 1024
PROJECT_GONE = "The project no longer exists."


class ProjectGone(Exception):
    """The project was deleted, or is no longer the caller's, between the checks."""


def limit_gb():
    """The limit in GB, or ``None`` for no limit."""
    return ManagerSettings.objects.filter(pk=1).values_list('user_scene_limit_gb', flat=True).first()


def used_bytes(user) -> int:
    """The sum of ``scene_size`` over every asset in the projects ``user`` owns."""
    return Asset.objects.filter(project__owner=user).aggregate(total=Sum('scene_size'))['total'] or 0


def refusal(gb) -> Refusal:
    """The coded 400 that names the limit."""
    return Refusal(400, 'scene_limit',
                   f"This scene would take you over your limit of {gb} GB of scenes. "
                   "Delete scenes you no longer need, or ask an administrator.")


def _is_limited(user) -> bool:
    """Whether the limit applies to ``user``: a person who is not an admin."""
    return roles.is_person(user) and not roles.is_admin(user)


def _refuse_if_over(user, new_bytes) -> None:
    gb = limit_gb()
    if gb is not None and used_bytes(user) + new_bytes > gb * BYTES_PER_GB:
        raise refusal(gb)


def check_early(user, content_length) -> None:
    """The first check: ``Content-Length`` less the form overhead against what is left (no lock)."""
    try:
        new_bytes = int(content_length or 0) - FORM_OVERHEAD
    except (TypeError, ValueError):
        return
    if new_bytes > 0 and _is_limited(user):
        _refuse_if_over(user, new_bytes)


def check_size(user, size) -> None:
    """The second check: the file's real size, before the scene is read (no lock)."""
    if _is_limited(user):
        _refuse_if_over(user, size)


@contextmanager
def locked_for_insert(user, project, new_bytes):
    """The last check, as the opening of the insert's one transaction.

    Locks the caller's and the project owner's user rows in one statement in pk order, reads the project
    again, then checks the limit. The caller inserts inside the ``with``. Yields whether the uploader is an
    admin, from the same locked row (stored on the asset for the worker's scene guard, UR-SC-4).

    Raises:
        Refusal: 403 ``account_inactive`` (the caller is no longer an active person).
        ProjectGone: the project is gone, or (for a person who is not an admin) is no longer the caller's.
        Refusal: 400 ``scene_limit``.
    """
    pks = sorted({pk for pk in (user.pk, project.owner_id) if pk is not None})
    with transaction.atomic():
        rows = {row.pk: row for row in lock_own_rows(get_user_model().objects.filter(pk__in=pks).order_by('pk'))}
        # The role comes from the locked row, never from the request's user: an admin demoted or a person
        # deactivated during a long upload is decided as they are now (their account is read under the lock).
        caller = rows.get(user.pk)
        if caller is None or not roles.is_person(caller):
            raise Refusal(403, 'account_inactive', "This account cannot upload scenes.")
        owners = list(Project.objects.filter(pk=project.pk).values_list('owner_id', flat=True))
        admin = roles.is_admin(caller)
        if not owners or (not admin and owners[0] != caller.pk):
            raise ProjectGone()
        if not admin:
            _refuse_if_over(caller, new_bytes)
        yield admin
