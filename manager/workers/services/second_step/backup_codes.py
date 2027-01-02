# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Paper codes: ten codes that each sign a person in once when the phone is not at hand.

A code is 12 Crockford base32 characters (60 random bits), shown as ``XXXX-XXXX-XXXX``
and stored only as a hash that includes the user's id, so a search over a stolen
database tests one account at a time. A used row stays: the number left can be told.
"""
import hashlib
import secrets

from django.views.decorators.debug import sensitive_variables

from ...enrollment_key import CROCKFORD_ALPHABET
from ...models import BackupCode
from .totp import PAPER_CODE_LENGTH

CODES_PER_SET = 10
HASH_PREFIX = b'sethlans-backup-code\n'


@sensitive_variables()
def hash_code(user_pk: int, code: str) -> str:
    """The stored hash of a code without hyphens."""
    return hashlib.sha256(HASH_PREFIX + f'{user_pk}\n{code}'.encode('ascii')).hexdigest()


@sensitive_variables()
def _shown(code: str) -> str:
    return '-'.join(code[start:start + 4] for start in range(0, PAPER_CODE_LENGTH, 4))


@sensitive_variables()
def replace_set(user_pk: int) -> list[str]:
    """Replace all paper codes of the user by ten new ones; returns them as shown, for this one time.

    Call it in a transaction, under the user's row lock.
    """
    codes = [''.join(secrets.choice(CROCKFORD_ALPHABET) for _ in range(PAPER_CODE_LENGTH))
             for _ in range(CODES_PER_SET)]
    BackupCode.objects.filter(user_id=user_pk).delete()
    BackupCode.objects.bulk_create(BackupCode(user_id=user_pk, code_hash=hash_code(user_pk, code)) for code in codes)
    return [_shown(code) for code in codes]


@sensitive_variables()
def use_up(user_pk: int, code: str, now) -> bool:
    """Use a code up; ``False`` when it is wrong or was used already (of two tries at once exactly one wins)."""
    return BackupCode.objects.filter(
        user_id=user_pk, code_hash=hash_code(user_pk, code), used_at__isnull=True).update(used_at=now) == 1


def count_left(user_pk: int) -> int:
    """How many codes the user has not used yet."""
    return BackupCode.objects.filter(user_id=user_pk, used_at__isnull=True).count()
