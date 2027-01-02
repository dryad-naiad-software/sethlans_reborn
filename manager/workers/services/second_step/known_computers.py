# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Remembered computers: browsers that are not asked for the code for 30 days.

The browser keeps a random value in a cookie, the database its hash. The cookie goes only
to the sign-in routes, and each user has one of their own, so people who share a browser
do not overwrite each other. It counts only after the right password, and only while the
password and the second step are those it was made with.
"""
import hashlib
import logging
import secrets
from datetime import timedelta
from typing import NamedTuple, Optional

from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from ...models import KnownComputer
from ...refusals import Refusal
from . import own_session

logger = logging.getLogger(__name__)

REMEMBERED_FOR = timedelta(days=30)
MAX_PER_USER = 10
COOKIE_PATH = '/api/auth/login/'
SESSION_KEY = 'known_computer'  # the id of the row a session was made with
NOT_FOUND_TEXT = "This computer is no longer in the list."


class Remembered(NamedTuple):
    """A new row's id and the value for the cookie, which is kept nowhere else."""
    pk: int
    token: str

    def __repr__(self):
        """Without the value: this text may end up in a log or an error report."""
        return f'Remembered(pk={self.pk})'


def cookie_name(user_pk: int) -> str:
    return f'sethlans_known_{user_pk}'


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode('utf-8', 'surrogatepass')).hexdigest()


def _valid_rows(user, mark: str, now):
    """The user's rows that still count. ``user`` and ``mark`` come from one read."""
    return KnownComputer.objects.filter(
        user_id=user.pk, mark=mark, password_state=user.get_session_auth_hash(), created_at__gt=now - REMEMBERED_FOR)


@sensitive_variables()
def remember(user, mark: str, browser: str) -> Remembered:
    """Add a computer; expired ones go, and of more than ``MAX_PER_USER`` the oldest.

    Call it in a transaction, under the user's row lock.
    """
    now = timezone.now()
    rows = KnownComputer.objects.filter(user_id=user.pk)
    rows.filter(created_at__lte=now - REMEMBERED_FOR).delete()
    newest_first = list(rows.order_by('-created_at', '-pk').values_list('pk', flat=True))
    rows.filter(pk__in=newest_first[MAX_PER_USER - 1:]).delete()
    token = secrets.token_urlsafe(32)
    row = KnownComputer.objects.create(
        user_id=user.pk, token_hash=_hash(token), mark=mark, password_state=user.get_session_auth_hash(),
        browser=browser, created_at=now, last_used_at=now)
    return Remembered(row.pk, token)


@sensitive_variables()
def use(user, mark: str, token: str) -> Optional[int]:
    """The id of the remembered computer this cookie value stands for, or ``None`` when it does not count.

    Only after the right password. The time is set by one filtered update, which also decides: a row forgotten
    meanwhile neither counts nor comes back.
    """
    now = timezone.now()
    row = _valid_rows(user, mark, now).filter(token_hash=_hash(token))
    pk = row.values_list('pk', flat=True).first()
    return pk if pk is not None and row.update(last_used_at=now) else None


def set_cookie(response, user_pk: int, token: str) -> None:
    """Give the browser its value. Nothing extends the 30 days later."""
    _write_cookie(response, user_pk, token, int(REMEMBERED_FOR.total_seconds()))


def remove_cookie(response, user_pk: int) -> None:
    """Take a value that no longer counts away from the browser."""
    _write_cookie(response, user_pk, '', 0)


@sensitive_variables()
def _write_cookie(response, user_pk: int, token: str, max_age: int) -> None:
    response.set_cookie(
        cookie_name(user_pk), token, max_age=max_age, path=COOKIE_PATH, secure=True, httponly=True, samesite='Strict')


def listed(user, mark: str, this_pk) -> list[dict]:
    """The computers that still count, newest first; ``this_pk`` is the one the asking session was made with."""
    rows = _valid_rows(user, mark, timezone.now()).order_by('-created_at', '-pk')
    return [{'id': row.pk, 'browser': row.browser, 'created_at': row.created_at, 'last_used_at': row.last_used_at,
             'expires_at': row.created_at + REMEMBERED_FOR, 'this_computer': row.pk == this_pk} for row in rows]


def forget(user_pk: int, session_key, computer_pk: int) -> None:
    """Forget one of the person's own computers; a session that runs there goes on."""
    with transaction.atomic():
        own_session.lock_signed_in(user_pk, session_key)
        if not KnownComputer.objects.filter(pk=computer_pk, user_id=user_pk).delete()[0]:
            raise Refusal(404, 'not_found', NOT_FOUND_TEXT)
    logger.info("User id=%s forgot the remembered computer id=%s.", user_pk, computer_pk)
