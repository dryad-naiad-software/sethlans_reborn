# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The verify code of this worker (worker management WM-ID-5).

The first 8 Crockford base32 characters of
``HMAC-SHA256(key=SHA-256(token), msg="sethlans-verify\n" + manager_id)``:
the first 40 bits of the digest, 5 bits per character, most significant
first, no hyphen. The manager computes the same code from the row's token and
its own id; the admin compares the two before pressing Accept. It changes
whenever the token does. The token is never logged.
"""
import hashlib
import hmac
from typing import Optional

from sethlans_worker_agent import config_store
from sethlans_worker_agent.enrollment_key import CROCKFORD_ALPHABET

PREFIX = "sethlans-verify\n"
CODE_LENGTH = 8
_DIGEST_BYTES = CODE_LENGTH * 5 // 8


def verify_code_for(token, manager_id) -> Optional[str]:
    """The 8-character code, or ``None`` when the token or the manager id is missing."""
    if not token or not manager_id:
        return None
    key = hashlib.sha256(token.encode("utf-8")).digest()
    digest = hmac.new(key, (PREFIX + manager_id).encode("utf-8"), hashlib.sha256).digest()
    bits = int.from_bytes(digest[:_DIGEST_BYTES], "big")
    return "".join(CROCKFORD_ALPHABET[(bits >> (5 * (CODE_LENGTH - 1 - index))) & 31] for index in range(CODE_LENGTH))


def code_from(data) -> Optional[str]:
    """The code of the token and manager id in an already loaded config dict, or ``None``."""
    manager = data.get("manager") if isinstance(data, dict) else None
    if not isinstance(manager, dict):
        return None
    token, manager_id = manager.get("api_token"), manager.get("manager_id")
    return verify_code_for(token, manager_id) if isinstance(token, str) and isinstance(manager_id, str) else None


def current_code() -> Optional[str]:
    """The code of the saved token and manager id (``config.json`` only), or ``None``; never raises."""
    # config.json's token only: a token set by environment variable gives a code the manager will not match (fails safe)
    try:
        return verify_code_for(config_store.get("manager.api_token"), config_store.get("manager.manager_id"))
    except (OSError, ValueError, AttributeError):
        return None
