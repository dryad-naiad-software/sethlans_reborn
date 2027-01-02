# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Checking a code a person typed, for signing in and for changing the second step.

``counted`` goes round the whole transaction, ``use_up`` stands in it, under the user's row lock::

    with check_code.counted(address, user_pk, typed):
        with transaction.atomic():
            ...lock the user and read everything afresh...
            check_code.use_up(row, typed, wrong_status=400)
"""
import logging
import time
from contextlib import contextmanager

from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from ...refusals import Refusal
from .. import login_limits
from ..user_alerts import raise_sign_in_guessing
from . import backup_codes, secret_box, totp

logger = logging.getLogger(__name__)

WARN_AT_WRONG_CODES = 10

WRONG_PHONE_TEXT = "That code is not right. Use the newest one from your phone."
WRONG_PAPER_TEXT = "That code is not right, or it was used already."
UNREADABLE_TEXT = ("The manager can no longer check phone codes for this account. Use a paper code, or ask an admin "
                   "to turn the phone code off.")
TOO_MANY_CODES_TEXT = "Too many wrong codes. Use a paper code, or try again later."


class WrongCode(Refusal):
    """The code is wrong or was used already; the only outcome that stays in the counts."""

    def __init__(self, status_code: int, is_paper: bool):
        super().__init__(status_code, 'wrong_code', WRONG_PAPER_TEXT if is_paper else WRONG_PHONE_TEXT)


def _count(address: str, user_pk: int, is_paper: bool) -> login_limits.Attempt:
    """Count the try, or refuse it unchecked. The alert is committed before the refusal is raised."""
    attempt = (login_limits.record_paper_code(address) if is_paper
               else login_limits.record_phone_code(address, user_pk))
    if not attempt.blocked:
        return attempt
    if not attempt.account_blocked:
        raise Refusal(429, 'too_many_attempts', login_limits.TOO_MANY_TEXT)
    logger.warning("User id=%s: phone codes are refused for now, after too many wrong ones.", user_pk)
    raise_sign_in_guessing(user_pk)
    raise Refusal(429, 'too_many_attempts', TOO_MANY_CODES_TEXT)


@contextmanager
def counted(address: str, user_pk: int, typed: totp.TypedCode):
    """Count one try before the block checks it; only a wrong code stays counted.

    Every other refusal of the block says nothing about the code, so it takes the try back. The block must have
    closed its transaction when it ends. Raises 429 ``too_many_attempts``, for a right code too.
    """
    attempt = _count(address, user_pk, typed.is_paper)
    try:
        yield
    except WrongCode:
        if attempt.codes_in_day == WARN_AT_WRONG_CODES:
            logger.warning("User id=%s: %d wrong phone codes within 24 hours.", user_pk, WARN_AT_WRONG_CODES)
            raise_sign_in_guessing(user_pk)
        raise
    except Refusal:
        attempt.release()
        raise
    attempt.release()


@sensitive_variables()
def _phone_code_fits(row, code: str) -> bool:
    try:
        secret = secret_box.unseal(row.user_id, row.secret)
    except secret_box.SecretUnreadable:
        raise Refusal(409, 'second_step_unreadable', UNREADABLE_TEXT) from None
    now_step = totp.step_at(time.time())
    step = totp.matching_step(secret, code, now_step)
    return step is not None and totp.use_up_step(row, step, now_step)


@sensitive_variables()
def use_up(row, typed: totp.TypedCode, *, wrong_status: int) -> None:
    """Check the code and use it up. ``row`` is the ``SecondStep`` read under the user's row lock.

    Raises:
        WrongCode: with ``wrong_status``: 401 at sign-in, 400 where a session asks (the web app takes a 401
            there for a lost session).
        Refusal: 409 ``second_step_unreadable``, never for a paper code.
    """
    fits = (backup_codes.use_up(row.user_id, typed.code, timezone.now()) if typed.is_paper
            else _phone_code_fits(row, typed.code))
    if not fits:
        raise WrongCode(wrong_status, typed.is_paper)
