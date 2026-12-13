# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The verify code (worker management WM-ID-5) as a pure function.

The vector below was computed once with plain ``hashlib`` and ``hmac`` from
the spec's text, not from the code under test: the first 8 Crockford base32
characters (5 bits each, most significant first) of
``HMAC-SHA256(key=SHA-256(token), msg="sethlans-verify\n" + manager_id)``.
The worker computes the same code from its saved token and the manager id it
stores (the worker's own tests pin the same vector).
"""

import hashlib
import hmac

import pytest

from workers.services import verify_code
from workers.services.verify_code import verify_code_for

TOKEN = '0123456789abcdef0123456789abcdef01234567'
MANAGER_ID = '00000000-0000-0000-0000-000000000042'
ALPHABET = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'


def _expected(token, manager_id):
    key = hashlib.sha256(token.encode()).digest()
    digest = hmac.new(key, f'sethlans-verify\n{manager_id}'.encode(), hashlib.sha256).digest()
    bits = ''.join(f'{byte:08b}' for byte in digest[:5])
    return ''.join(ALPHABET[int(bits[i:i + 5], 2)] for i in range(0, 40, 5))


def test_the_code_follows_the_spec():
    """WM-ID-5: eight Crockford characters from the HMAC keyed by the token's SHA-256."""
    code = verify_code_for(TOKEN, MANAGER_ID)

    assert code == _expected(TOKEN, MANAGER_ID)
    assert len(code) == 8 and set(code) <= set(ALPHABET)


def test_the_code_pins_a_vector():
    """WM-ID-5: a fixed token and manager id give a fixed code."""
    assert verify_code_for(TOKEN, MANAGER_ID) == '1DRHS1KR'


def test_the_code_changes_with_the_token_and_the_manager():
    """WM-ID-5: a re-enrollment (new token) gives a new code; another manager gives another."""
    base = verify_code_for(TOKEN, MANAGER_ID)

    assert verify_code_for(TOKEN[:-1] + '8', MANAGER_ID) != base
    assert verify_code_for(TOKEN, MANAGER_ID[:-1] + '3') != base


@pytest.mark.parametrize('token, manager_id', [(None, MANAGER_ID), ('', MANAGER_ID), (TOKEN, None), (TOKEN, '')])
def test_a_missing_token_or_manager_id_gives_none(token, manager_id):
    """WM-ID-5: null when the row has no token."""
    assert verify_code_for(token, manager_id) is None


def test_the_worker_without_a_user_has_no_code(monkeypatch):
    """WM-ID-5: a worker row with no user has no code."""
    monkeypatch.setattr(verify_code.runtime_state, 'manager_id', MANAGER_ID)

    class Row:
        user = None

    assert verify_code.worker_verify_code(Row()) is None
