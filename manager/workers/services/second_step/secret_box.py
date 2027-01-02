# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The secret of a phone, encrypted for the database.

The key is made from the manager's ``SECRET_KEY`` and the user's id. So a copy of the
database alone gives no codes, and a value moved to another user's row cannot be read.
"""
import base64
import logging

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings
from django.utils.encoding import force_bytes
from django.views.decorators.debug import sensitive_variables

logger = logging.getLogger(__name__)

KEY_INFO = b'sethlans second step:'


class SecretUnreadable(Exception):
    """The stored secret cannot be decrypted; the phone's codes cannot be checked."""


@sensitive_variables()
def _box(user_pk: int) -> Fernet:
    info = KEY_INFO + str(user_pk).encode('ascii')
    key = HKDF(algorithm=SHA256(), length=32, salt=None, info=info).derive(force_bytes(settings.SECRET_KEY))
    return Fernet(base64.urlsafe_b64encode(key))


@sensitive_variables()
def seal(user_pk: int, secret: bytes) -> str:
    """The encrypted form to store."""
    return _box(user_pk).encrypt(secret).decode('ascii')


@sensitive_variables()
def unseal(user_pk: int, sealed: str) -> bytes:
    """The secret in clear.

    Raises:
        SecretUnreadable: another ``SECRET_KEY``, another user's value or a damaged one. The cause is in the
            log; the caller must refuse the phone code, never skip the check.
    """
    try:
        return _box(user_pk).decrypt(sealed.encode('utf-8'))
    except InvalidToken:
        logger.warning(
            "The phone codes of user id=%s cannot be checked: the stored secret does not fit this manager's "
            "secret key. Was the secret_key file replaced?", user_pk)
        raise SecretUnreadable() from None
