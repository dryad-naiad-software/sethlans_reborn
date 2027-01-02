# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A sign-in after the right password and before the code.

It lies in an anonymous session: no user is signed in there, so every other route, the
rendered files and the check before a large upload refuse it without knowing about it.
"""
import logging
import time
from dataclasses import dataclass
from typing import Optional

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils.crypto import constant_time_compare
from django.views.decorators.debug import sensitive_variables

from ...models import AccountApproval, SecondStep
from ...refusals import Refusal
from ..row_locks import lock_own_rows
from . import backup_codes, check_code, known_computers
from .session_mark import mark_of

logger = logging.getLogger(__name__)

SESSION_KEY = 'second_step_sign_in'
VALID_SECONDS = 300
EXPIRED_CODE = 'sign_in_expired'
EXPIRED_TEXT = "This sign-in has ended. Enter your password again."


@dataclass(frozen=True)
class HalfSignIn:
    """What was true when the password was right. ``password_state`` is the user's session hash."""
    user_pk: int
    password_state: str
    mark: str


@dataclass(frozen=True)
class Finished:
    """The user to sign in, the mark for the session, and the remembered computer when one was asked for."""
    user: object
    mark: str
    computer: Optional[known_computers.Remembered]


def begin(request, user, mark: str) -> None:
    """Keep the half-finished sign-in in a new anonymous session; whoever was signed in there is signed out."""
    request.session.flush()
    request.session[SESSION_KEY] = {
        'user': user.pk, 'hash': user.get_session_auth_hash(), 'mark': mark, 'started': time.time()}


def expired() -> Refusal:
    """401: the password has to be typed again."""
    return Refusal(401, EXPIRED_CODE, EXPIRED_TEXT)


def read(session) -> HalfSignIn:
    """The half-finished sign-in of the session, or 401 when there is none, it is too old or from the future."""
    kept = session.get(SESSION_KEY)
    if kept is None or not 0 <= time.time() - kept['started'] <= VALID_SECONDS:
        raise expired()
    return HalfSignIn(kept['user'], kept['hash'], kept['mark'])


def forget(session) -> None:
    """End it. A session that holds something else is left alone."""
    if SESSION_KEY in session:
        session.flush()


def _locked_as_it_was(half: HalfSignIn):
    """Lock the user; returns the user and the second step when nothing changed since the password, else 401.

    The account is read after the lock, in a query of its own: PostgreSQL returns a joined one as it was before
    the wait.
    """
    user = lock_own_rows(get_user_model().objects.filter(pk=half.user_pk)).first()
    if user is None or not user.is_active:
        raise expired()
    account = getattr(user, 'account', None)
    if account is not None and account.approval != AccountApproval.APPROVED:
        raise expired()
    row = SecondStep.objects.filter(user_id=user.pk).first()
    same = constant_time_compare(half.password_state, user.get_session_auth_hash()) and half.mark == mark_of(user)
    if row is None or not same:
        raise expired()
    return user, row


@sensitive_variables('typed')
def finish(half: HalfSignIn, typed, address: str, browser: Optional[str]) -> Finished:
    """Check the code and use it up; ``browser`` is a name for the list when the computer is to be remembered.

    The caller starts the session afterwards. When the second step changes in between, that session carries the
    old mark and is over at once.
    """
    computer = None
    with check_code.counted(address, half.user_pk, typed):
        with transaction.atomic():
            user, row = _locked_as_it_was(half)
            check_code.use_up(row, typed, wrong_status=401)
            if browser is not None:
                computer = known_computers.remember(user, half.mark, browser)
            left = backup_codes.count_left(user.pk) if typed.is_paper else None
    if typed.is_paper:
        logger.info("User id=%s signed in with a paper code; %d left.", user.pk, left)
    if computer is not None:
        logger.info("User id=%s has a computer remembered (id=%s).", user.pk, computer.pk)
    return Finished(user, half.mark, computer)
