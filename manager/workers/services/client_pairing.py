# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Pairing codes and client tokens (Blender add-on BA-MGR-2, -4).

The views stay thin; the rules live here:

- A code is 8 Crockford base32 characters (40 bits), shown as
  ``XXXX-XXXX``, normalised like the enrollment key, stored only as
  ``sha256(b"sethlans-client-pairing\\n" + code)``.  It lives 10 minutes
  and works once.  A user has at most one unused code per client kind:
  making one deletes the others of that kind in the same transaction.
- Expired and used codes are deleted on every create and redeem.
- Redeeming marks the code used with a conditional update, so of two
  redeems at once exactly one wins, and creates the token
  (``"sbt_" + token_urlsafe(32)``, 256 random bits), stored only as its
  SHA-256 with a short prefix for the list.  A user has at most
  ``MAX_TOKENS_PER_USER`` tokens.

No code, token or hash is ever logged here.
"""

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError, connections, router, transaction
from django.db.models import Q
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from ..enrollment_key import CROCKFORD_ALPHABET
from ..models import ClientPairingCode, ClientToken
from .second_step import own_session

CODE_LENGTH = 8
CODE_RE = re.compile(r"^[0-9A-HJKMNP-TV-Z]{8}$")
CODE_LIFETIME = timedelta(minutes=10)
CODE_HASH_PREFIX = b"sethlans-client-pairing\n"
AMBIGUOUS_CHARS = ('I', 'L', 'O', 'U')

TOKEN_PREFIX = "sbt_"
TOKEN_MAX_LENGTH = 64
KEY_PREFIX_LENGTH = 12
MAX_TOKENS_PER_USER = 20

# A new code that collides with a live one (2**-40 per live code) is drawn again.
_CODE_ATTEMPTS = 3


class InvalidCode(Exception):
    """The code is wrong, expired, used, of another kind, or its user is inactive."""


class SessionEnded(Exception):
    """The session that asked for a code was ended before the code was made."""


class TooManyComputers(Exception):
    """The code's user already has ``MAX_TOKENS_PER_USER`` tokens."""


@dataclass(frozen=True)
class IssuedToken:
    """A redeem's result: the token in clear (shown once) and its row."""
    token: str
    row: ClientToken


def normalize_code(raw) -> str:
    """Return the canonical 8-character code, or raise ``ValueError``.

    Strip, upper-case, drop ``-`` and spaces; ``I``, ``L``, ``O`` and ``U``
    are refused, not substituted (as ``enrollment_key.normalize`` does).
    """
    if not isinstance(raw, str):
        raise ValueError("The code must be a string.")
    code = raw.strip().upper().replace('-', '').replace(' ', '')
    if any(ch in code for ch in AMBIGUOUS_CHARS):
        raise ValueError("The code never contains I, L, O or U.")
    if not CODE_RE.match(code):
        raise ValueError("The code is 8 characters.")
    return code


def format_code(code: str) -> str:
    """``ABCDEFGH`` -> ``ABCD-EFGH``."""
    return f"{code[:4]}-{code[4:]}"


def hash_code(code: str) -> str:
    """The stored hash of a normalised code."""
    return hashlib.sha256(CODE_HASH_PREFIX + code.encode('ascii')).hexdigest()


def hash_token(token: str) -> str:
    """The stored hash of a client token."""
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def _new_code() -> str:
    return ''.join(secrets.choice(CROCKFORD_ALPHABET) for _ in range(CODE_LENGTH))


def delete_stale_codes(now) -> None:
    """Delete every used or expired code, of every user (BA-MGR-2)."""
    ClientPairingCode.objects.filter(Q(used_at__isnull=False) | Q(expires_at__lte=now)).delete()


def _lock_user(user_id):
    """Lock the user's row for the rest of the transaction (one user's writes go one at a time).

    SQLite has no row locks and writes one transaction at a time anyway; the
    read is skipped there, so a transaction that starts here still begins
    with a write (a read first could fail with "database is locked" when it
    later writes).
    """
    model = get_user_model()
    if connections[router.db_for_write(model)].features.has_select_for_update:
        model.objects.select_for_update().filter(pk=user_id).exists()


def _check_session(user_id, session_key) -> None:
    """Under the user lock: the session must still be signed in, as the account is now."""
    user = get_user_model().objects.filter(pk=user_id, is_active=True).first()
    if user is None or own_session.load_live(session_key, user) is None:
        raise SessionEnded()


@sensitive_variables('code')
def create_code(user, client_kind, *, session_key=None):
    """Make a code for ``user`` and ``client_kind`` (BA-MGR-2, -3).

    Returns ``(display_code, expires_at)``.  The user's other unused codes
    of the same kind are deleted in the same transaction; codes of other
    kinds stay.  The user's row is locked first, so two creates of one user
    go one after the other and leave one unused code per kind on
    PostgreSQL and MySQL too.

    ``session_key``: the session that asks (``''`` for none), checked again
    after the lock, since it may have ended while this waited; a code made then
    would outlive it.  ``None`` only where no session is involved.

    Raises:
        SessionEnded: that session is over; no code is made.
    """
    for attempt in range(_CODE_ATTEMPTS):
        code = _new_code()
        now = timezone.now()
        expires_at = now + CODE_LIFETIME
        try:
            with transaction.atomic():
                _lock_user(user.pk)
                if session_key is not None:
                    _check_session(user.pk, session_key)
                delete_stale_codes(now)
                ClientPairingCode.objects.filter(
                    user=user, client_kind=client_kind, used_at__isnull=True,
                ).delete()
                ClientPairingCode.objects.create(
                    user=user, client_kind=client_kind, code_hash=hash_code(code), expires_at=expires_at,
                )
        except IntegrityError:
            if attempt + 1 == _CODE_ATTEMPTS:
                raise
            continue
        return format_code(code), expires_at
    raise AssertionError("unreachable")  # pragma: no cover


@sensitive_variables('code')
def _live_code_row(code, client_kind, now):
    """The unused, unexpired code row of this kind, or ``None``."""
    return ClientPairingCode.objects.select_related('user').filter(
        code_hash=hash_code(code), client_kind=client_kind, used_at__isnull=True, expires_at__gt=now,
    ).first()


@sensitive_variables('token')
def _new_token(row, name, client_version, host_version):
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    created = ClientToken.objects.create(
        user=row.user,
        client_kind=row.client_kind,
        name=name,
        key_hash=hash_token(token),
        key_prefix=token[:KEY_PREFIX_LENGTH],
        client_version=client_version,
        host_version=host_version,
    )
    return IssuedToken(token=token, row=created)


@sensitive_variables('code', 'issued')
def redeem_code(*, code, client_kind, computer_name, client_version, host_version):
    """Redeem a normalised code for a new client token (BA-MGR-4 steps 3-5).

    The count before the transaction is the fast path.  Inside it, the
    user's row is locked first (user, then code, the order of
    ``create_code``, so the two never deadlock); then the code is marked used
    only while still unused and unexpired, and the tokens are counted again
    under the user lock, so the cap is exact; going over it rolls the code
    back to unused.

    Raises:
        InvalidCode: no live code of this kind matches, its user is
            inactive (read again after the user lock), or another redeem used it first.
        TooManyComputers: the user has ``MAX_TOKENS_PER_USER`` tokens; the
            code stays unused.
    """
    now = timezone.now()
    delete_stale_codes(now)
    row = _live_code_row(code, client_kind, now)
    if row is None or not row.user.is_active:
        raise InvalidCode()
    if ClientToken.objects.filter(user=row.user).count() >= MAX_TOKENS_PER_USER:
        raise TooManyComputers()
    with transaction.atomic():
        _lock_user(row.user_id)
        if not get_user_model().objects.filter(pk=row.user_id, is_active=True).exists():
            raise InvalidCode()  # deactivated while this redeem waited for the lock (UR-MG-3)
        used_at = timezone.now()
        won = ClientPairingCode.objects.filter(
            pk=row.pk, used_at__isnull=True, expires_at__gt=used_at,
        ).update(used_at=used_at)
        if won == 0:
            raise InvalidCode()
        if ClientToken.objects.filter(user_id=row.user_id).count() >= MAX_TOKENS_PER_USER:
            raise TooManyComputers()
        issued = _new_token(row, computer_name, client_version, host_version)
    return issued
