# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Checking a username and password for sign in (UR-SI-1), and starting the session.

``check_credentials`` runs one password hash on every path: the user's own
hash when there is a usable one, else a hash of a throw-away value (missing
user, worker's service user, unusable password). So the time says nothing
about whether a name exists. Only a right password with an out-of-date hash
runs a second one, to store it again (as Django does).
"""
from dataclasses import dataclass
from typing import Optional

from django.contrib.auth import get_user_model, login
from django.contrib.auth.hashers import check_password, is_password_usable, make_password

from ..models import AccountApproval
from .second_step.session_mark import SESSION_MARK_KEY, mark_of

SESSION_BACKEND = 'workers.auth_backend.SessionModelBackend'


@dataclass(frozen=True)
class Credentials:
    """The outcome: ``user`` is set only for a right password of a person's row.

    ``mark`` and ``second_step`` come from the same read as the password hash that was checked.
    """
    user: Optional[object]
    pending: bool = False
    mark: str = ''
    second_step: bool = False


def hash_matches(password: str, encoded: str, setter=None) -> bool:
    """One ``check_password``; a stored value no hasher knows is a wrong password.

    ``setter`` is called with the raw password after a right one when the stored
    hash is out of date (Django's upgrade hook).
    """
    try:
        return check_password(password, encoded, setter)
    except ValueError:
        return False


def _upgraded(user, raw: str) -> bool:
    """Store the password again with the current hasher, only while the hash just checked is still the stored one.

    A password changed meanwhile (an own change, an admin reset) is never overwritten: no row, no sign in.
    """
    new = make_password(raw)
    if not get_user_model().objects.filter(pk=user.pk, password=user.password).update(password=new):
        return False
    user.password = new  # the session hash of this sign in is made from the stored one
    return True


def check_credentials(username: str, password: str) -> Credentials:
    """One hash, then the verdict. ``Credentials(None)`` is the plain 401.

    Where there is no hash to check (no such user, a worker's service user, an
    unusable password) a hash of the given password is made and dropped: the same
    cost, so the time says nothing about whether a name exists.
    """
    user = (
        get_user_model().objects.select_related('account', 'worker_profile', 'second_step')
        .filter(username=username).first() if username else None
    )
    usable = user is not None and not hasattr(user, 'worker_profile') and is_password_usable(user.password)
    if not usable:
        make_password(password)
        return Credentials(None)
    outdated = []
    if not hash_matches(password, user.password, outdated.append):
        return Credentials(None)
    account = getattr(user, 'account', None)
    if account is not None and account.approval != AccountApproval.APPROVED:
        return Credentials(None, pending=account.approval == AccountApproval.PENDING)
    if not user.is_active:
        return Credentials(None)
    if outdated and not _upgraded(user, outdated[0]):
        return Credentials(None)
    return Credentials(user, mark=mark_of(user), second_step=hasattr(user, 'second_step'))


def start_session(request, user, mark: str) -> None:
    """Sign ``user`` in: the only way a session of a person begins.

    ``mark`` is the account's session mark as read together with what was checked, never one read later: when
    the second step changes in between, this session is over at once.

    The flush comes first because ``login()`` keeps the session key when the same user signs in again; every
    sign-in gets a new one, and a session that had ended stays ended.
    """
    request.session.flush()
    login(request, user, backend=SESSION_BACKEND)
    request.session[SESSION_MARK_KEY] = mark
