# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What a signed-in person does to their own second step: turn it on, replace the phone, make new
paper codes, turn it off.

Every change needs the password, and a code as well while it is on. Passwords are hashed before
the transaction; inside it the user's row is locked first and everything is read again. The
session that asks goes on, every other one of the account ends; connected editors stay.
"""
import base64
import logging
import time
from contextlib import nullcontext
from typing import Optional
from urllib.parse import quote

from django.db import transaction
from django.views.decorators.debug import sensitive_variables

from ...models import Account, SecondStep
from ...rate_limiter import InMemoryRateLimiter
from ...refusals import Refusal
from .. import login_limits
from ..sign_in import hash_matches
from . import backup_codes, check_code, known_computers, own_session, secret_box, state, totp
from .qr import qr_rows
from .session_mark import SESSION_MARK_KEY, mark_of

logger = logging.getLogger(__name__)

SESSION_KEY = 'second_step_setup'
VALID_SECONDS = 600
MAX_WRONG_CODES = 20
ISSUER = 'Sethlans'
NAME_LENGTH = 40  # a longer one makes the picture too dense for a phone

WRONG_PASSWORD_TEXT = "That password is not right."
CODE_REQUIRED_TEXT = "Enter a code from your phone, or a paper code."
NOT_ON_TEXT = "The phone code is not on."
EXPIRED_TEXT = "This set-up has ended. Start again."
DIGITS_TEXT = "Enter the 6 digits from your phone."

# The codes tried per set-up, right or wrong, by user id and start. A set-up is over before its window is.
_confirm_tries = InMemoryRateLimiter(max_attempts=MAX_WRONG_CODES, window_seconds=VALID_SECONDS)


@sensitive_variables('password')
def _checked_password(user, password: str) -> str:
    """Count the try and compare; returns the stored hash the password fits."""
    key = str(user.pk)
    if login_limits.by_password_account.check_and_record(key):
        raise Refusal(429, 'too_many_attempts', login_limits.TOO_MANY_PASSWORDS_TEXT)
    stored = user.password
    if not hash_matches(password, stored):
        raise Refusal(400, 'wrong_password', WRONG_PASSWORD_TEXT)
    login_limits.by_password_account.forget(key)
    return stored


@sensitive_variables()
def _what_to_scan(username: str, secret: bytes) -> dict:
    """The secret as picture, as key and as address. The address names no settings: they are every app's defaults."""
    key = base64.b32encode(secret).decode('ascii').rstrip('=')
    label = quote(f'{ISSUER}:{username[:NAME_LENGTH]}', safe='')
    uri = f'otpauth://totp/{label}?secret={key}&issuer={ISSUER}'
    grouped = ' '.join(key[start:start + 4] for start in range(0, len(key), 4))
    return {'qr': qr_rows(uri), 'key': grouped, 'uri': uri, 'expires_in': VALID_SECONDS}


@sensitive_variables()
def start(user, password: str, typed: Optional[totp.TypedCode], address: str, session_key) -> dict:
    """Make a new secret that waits in the session; the account stays as it is. Returns what the phone scans.

    While it is on, a code is needed too: otherwise a session and the password would be enough to put another
    phone in the place of the owner's.
    """
    checked = _checked_password(user, password)
    with check_code.counted(address, user.pk, typed) if typed else nullcontext():
        with transaction.atomic():
            locked, store = own_session.lock_signed_in(user.pk, session_key, checked)
            row = SecondStep.objects.filter(user_id=user.pk).first()
            if row is not None and typed is None:
                raise Refusal(400, 'code_required', CODE_REQUIRED_TEXT)
            if row is not None:
                check_code.use_up(row, typed, wrong_status=400)
            secret = totp.new_secret()
            store[SESSION_KEY] = {
                'secret': secret_box.seal(user.pk, secret), 'hash': locked.get_session_auth_hash(),
                'mark': mark_of(locked), 'started': time.time()}
            own_session.write(store)
    return _what_to_scan(locked.username, secret)


def _is_over(user_pk: int, waiting) -> bool:
    """Whether there is no set-up to confirm: none, too old, from the future, or too many codes tried.

    Counts this try. In memory and by the start read under the lock, so a new start begins at zero.
    """
    if waiting is None or not 0 <= time.time() - waiting['started'] <= VALID_SECONDS:
        return True
    return _confirm_tries.check_and_record((user_pk, waiting['started']))


@sensitive_variables()
def _proven_step(user_pk: int, sealed: str, code: str) -> int:
    """The step of a right code of the new phone."""
    try:
        secret = secret_box.unseal(user_pk, sealed)
    except secret_box.SecretUnreadable:
        raise own_session.changed() from None
    now_step = totp.step_at(time.time())
    step = totp.matching_step(secret, code, now_step)
    if step is not None:
        return step
    minutes = totp.minutes_off(secret, code, now_step)
    if minutes is None:
        raise check_code.WrongCode(400, is_paper=False)
    unit = 'minute' if minutes == 1 else 'minutes'
    raise Refusal(400, 'clock_differs', (
        f"The manager's clock and your phone differ by about {minutes} {unit}. Correct the clock, then try again."))


@sensitive_variables()
def confirm(user_pk: int, typed: totp.TypedCode, session_key) -> list[str]:
    """Turn it on after a right code of the new phone; returns the paper codes, for this one time.

    The session keeps its key: a request that runs beside this one must not find itself signed out, or the
    page would leave and the codes be lost.
    """
    if typed.is_paper:
        raise Refusal(400, 'code_format', DIGITS_TEXT)
    codes = None
    with transaction.atomic():
        locked, store = own_session.lock_signed_in(user_pk, session_key)
        waiting = store.pop(SESSION_KEY, None)
        if not _is_over(user_pk, waiting):
            if (waiting['hash'], waiting['mark']) != (locked.get_session_auth_hash(), mark_of(locked)):
                raise own_session.changed()
            step = _proven_step(user_pk, waiting['secret'], typed.code)
            replaced = SecondStep.objects.filter(user_id=user_pk).exists()
            codes, store[SESSION_MARK_KEY] = state.turn_on(user_pk, waiting['secret'], step)
            store.pop(known_computers.SESSION_KEY, None)
        own_session.write(store)
    if codes is None:  # refused only now, so that the waiting secret is really gone
        raise Refusal(409, 'set_up_expired', EXPIRED_TEXT)
    logger.info("User id=%s %s.", user_pk, "replaced the phone of the phone code" if replaced
                else "turned the phone code on")
    return codes


@sensitive_variables()
def _prove(user, password: str, typed: totp.TypedCode, address: str, session_key, act):
    """Run ``act(store)`` in the transaction, after a right password and a right code of the account."""
    checked = _checked_password(user, password)
    with check_code.counted(address, user.pk, typed):
        with transaction.atomic():
            _, store = own_session.lock_signed_in(user.pk, session_key, checked)
            row = SecondStep.objects.filter(user_id=user.pk).first()
            if row is None:
                raise Refusal(409, 'second_step_not_on', NOT_ON_TEXT)
            check_code.use_up(row, typed, wrong_status=400)
            return act(store)


@sensitive_variables('password', 'typed', 'codes')
def new_backup_codes(user, password: str, typed: totp.TypedCode, address: str, session_key) -> list[str]:
    """Replace the paper codes; no session ends."""
    codes = _prove(user, password, typed, address, session_key, lambda _store: backup_codes.replace_set(user.pk))
    logger.info("User id=%s made new paper codes.", user.pk)
    return codes


@sensitive_variables('password', 'typed')
def turn_off(user, password: str, typed: totp.TypedCode, address: str, session_key) -> None:
    """Turn it off; only the session that asks goes on."""
    def act(store):
        state.clear(user.pk)
        store[SESSION_MARK_KEY] = Account.objects.values_list('session_mark', flat=True).get(user_id=user.pk)
        store.pop(known_computers.SESSION_KEY, None)
        store.pop(SESSION_KEY, None)
        own_session.write(store)

    _prove(user, password, typed, address, session_key, act)
    logger.info("User id=%s turned their phone code off.", user.pk)
