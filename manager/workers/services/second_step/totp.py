# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The 6-digit codes of an authenticator app (RFC 6238: HMAC-SHA-1, 30-second steps).

These are the settings every app assumes when the address names none. A code is right
for the step of now, the one before and the one after, so the phone's clock may differ
by about half a minute. Each code works once: see ``use_up_step``.
"""
import hmac
import re
import secrets
import struct
from typing import NamedTuple, Optional

from django.db.models import Q
from django.views.decorators.debug import sensitive_variables

from ...enrollment_key import CROCKFORD_ALPHABET
from ...models import SecondStep
from ...refusals import Refusal

SECRET_BYTES = 20
STEP_SECONDS = 30
DIGITS = 6
PAPER_CODE_LENGTH = 12

_PHONE_RE = re.compile(rf'[0-9]{{{DIGITS}}}')
_PAPER_RE = re.compile(rf'[{CROCKFORD_ALPHABET}]{{{PAPER_CODE_LENGTH}}}')

HINT_STEPS = 20  # 10 minutes either way

CODE_FORMAT_TEXT = "Enter the 6 digits from your phone, or a paper code of 12 characters."


class TypedCode(NamedTuple):
    """What a person typed, in its stored form, and which kind of code it is."""
    code: str
    is_paper: bool

    def __repr__(self):
        """Without the code: this text may end up in a log or an error report."""
        return f'TypedCode(is_paper={self.is_paper})'


def new_secret() -> bytes:
    """A fresh random secret for one phone."""
    return secrets.token_bytes(SECRET_BYTES)


def step_at(seconds: float) -> int:
    """The number of the 30-second step at this Unix time."""
    return int(seconds // STEP_SECONDS)


@sensitive_variables()
def code_at(secret: bytes, step: int) -> str:
    """The code of one step."""
    digest = hmac.digest(secret, struct.pack('>q', step), 'sha1')
    offset = digest[-1] & 0x0F
    number = struct.unpack_from('>I', digest, offset)[0] & 0x7FFFFFFF
    return str(number % 10 ** DIGITS).zfill(DIGITS)


@sensitive_variables()
def matching_step(secret: bytes, code: str, now_step: int) -> Optional[int]:
    """The step this code (6 ASCII digits) belongs to, or ``None`` when it is wrong for now and both neighbours."""
    for step in (now_step + 1, now_step, now_step - 1):
        if hmac.compare_digest(code_at(secret, step), code):
            return step
    return None


@sensitive_variables()
def minutes_off(secret: bytes, code: str, now_step: int) -> Optional[int]:
    """By how many minutes (at least 1) the phone's clock differs when the code is right for another time near now.

    ``None`` beyond 10 minutes. Only for the first code of a new phone: at sign-in it would help guessing.
    """
    for away in range(2, HINT_STEPS + 1):
        for step in (now_step - away, now_step + away):
            if hmac.compare_digest(code_at(secret, step), code):
                return max(1, round(away * STEP_SECONDS / 60))
    return None


def use_up_step(row: SecondStep, step: int, now_step: int) -> bool:
    """Store the matched step so that its code works once; ``False`` when it, or a later one, was used already.

    One conditional update, so of two sign-ins with one code exactly one wins. A stored step more than one
    ahead of now means that the clock was set back: it is ignored, else nobody got in until the clock caught up.
    Take ``now_step`` under the user's row lock: taken before a long wait it would look like a clock set back.
    """
    usable = Q(last_used_step__lt=step) | Q(last_used_step__gt=now_step + 1)
    return SecondStep.objects.filter(pk=row.pk).filter(usable).update(last_used_step=step) == 1


@sensitive_variables()
def read_typed(raw) -> TypedCode:
    """Tell a phone code from a paper code; spaces and hyphens are dropped, small letters are fine.

    Raises:
        Refusal: 400 ``code_format`` for anything else, also for a missing value or one that is not text.
    """
    text = ''.join(raw.split()).replace('-', '') if isinstance(raw, str) else ''
    if text.isascii():  # checked before upper(), which turns some other letters into ASCII ones
        text = text.upper()
        if _PHONE_RE.fullmatch(text):
            return TypedCode(text, is_paper=False)
        if _PAPER_RE.fullmatch(text):
            return TypedCode(text, is_paper=True)
    raise Refusal(400, 'code_format', CODE_FORMAT_TEXT)
