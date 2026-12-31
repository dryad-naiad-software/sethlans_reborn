# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The verify code of a worker (worker management WM-ID-5).

The admin compares it on the Machines page with the one the worker shows
before pressing Accept.  It is the first 8 Crockford base32 characters of
``HMAC-SHA256(key=SHA-256(token), msg="sethlans-verify\n" + manager_id)``:
the first 40 bits of the digest, 5 bits per character, most significant
first.  The token is the key, so the code changes whenever the token does
(every re-enrollment) and a relay that re-enrolls a row cannot show the
code of the real worker.  Pure functions; the token and the digest are
never logged.
"""

import hashlib
import hmac

from sethlans_manager import runtime_state

from ..enrollment_key import CROCKFORD_ALPHABET

VERIFY_PERSONALIZATION = "sethlans-verify\n"
CODE_LENGTH = 8
_DIGEST_BYTES = CODE_LENGTH * 5 // 8


def verify_code_for(token_key, manager_id):
    """Return the 8-character verify code, or ``None`` when the token or manager id is missing."""
    if not token_key or not manager_id:
        return None
    key = hashlib.sha256(token_key.encode('utf-8')).digest()
    digest = hmac.new(key, (VERIFY_PERSONALIZATION + manager_id).encode('utf-8'), hashlib.sha256).digest()
    bits = int.from_bytes(digest[:_DIGEST_BYTES], 'big')
    return ''.join(
        CROCKFORD_ALPHABET[(bits >> (5 * (CODE_LENGTH - 1 - index))) & 31]
        for index in range(CODE_LENGTH)
    )


def worker_verify_code(worker, token_key=None):
    """Return the code of ``worker`` from ``token_key`` or its user's token.

    The list loads ``user__auth_token`` with the rows, so this costs no
    query per row; the heartbeat answer passes the caller's own token.
    """
    if token_key is None:
        user = worker.user
        token = getattr(user, 'auth_token', None) if user is not None else None
        token_key = token.key if token is not None else None
    return verify_code_for(token_key, runtime_state.manager_id)
