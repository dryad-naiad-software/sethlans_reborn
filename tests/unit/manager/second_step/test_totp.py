# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The codes of an authenticator app: which ones are right, and what a person may type."""
import pytest

from workers.refusals import Refusal
from workers.services.second_step import totp

SECRET = b'12345678901234567890'  # the SHA-1 secret of the published test values
NOW = 60_000_000


@pytest.mark.parametrize('seconds, code', [
    (59, '287082'), (1111111109, '081804'), (1111111111, '050471'),
    (1234567890, '005924'), (2000000000, '279037'), (20000000000, '353130'),
])
def test_codes_are_those_of_rfc_6238(seconds, code):
    """Every authenticator app must show the same code: the published SHA-1 values, cut to 6 digits."""
    assert totp.code_at(SECRET, totp.step_at(seconds)) == code


@pytest.mark.parametrize('away, right', [(-2, False), (-1, True), (0, True), (1, True), (2, False)])
def test_a_code_is_right_for_now_and_both_neighbours_only(away, right):
    """The clocks may differ by about half a minute, not more; the answer says which step matched."""
    code = totp.code_at(SECRET, NOW + away)
    assert totp.matching_step(SECRET, code, NOW) == (NOW + away if right else None)


@pytest.mark.parametrize('typed, expected', [
    ('123456', ('123456', False)),
    (' 123 456 ', ('123456', False)),
    ('123\u00a0456', ('123456', False)),
    ('abcd-efgh-jkmn', ('ABCDEFGHJKMN', True)),
    ('0123 4567 8901', ('012345678901', True)),
])
def test_what_is_typed_is_read_as_a_phone_or_a_paper_code(typed, expected):
    """Spaces, hyphens and small letters are fine; the length tells the two kinds apart."""
    assert totp.read_typed(typed) == expected


@pytest.mark.parametrize('away, minutes', [(2, 1), (-8, 4), (8, 4), (20, 10), (-20, 10), (22, None), (-22, None)])
def test_a_first_code_says_how_far_the_clocks_differ(away, minutes):
    """Within ten minutes either way, as a hint while a phone is set up; nothing beyond."""
    assert totp.minutes_off(SECRET, totp.code_at(SECRET, NOW + away), NOW) == minutes


def test_a_typed_code_never_shows_itself():
    """It may end up in a log or an error report as text."""
    typed = totp.read_typed('123456')
    assert f'{typed} {typed!r}' == 'TypedCode(is_paper=False) TypedCode(is_paper=False)'


@pytest.mark.parametrize('typed', [
    None, 123456, '', '12345', '1234567',
    '\uff11\uff12\uff13\uff14\uff15\uff16',  # full-width digits
    'ABCD-EFGH-JKML',                        # L is never in a paper code
    'ABCD-EFGH-JKM\u017f',                   # a letter that upper() turns into S
], ids=['missing', 'number', 'blank', 'short', 'long', 'full-width', 'letter-l', 'long-s'])
def test_anything_else_is_refused_as_a_wrong_format(typed):
    """A missing value, one that is not text, and other characters get 400 ``code_format``."""
    with pytest.raises(Refusal) as refusal:
        totp.read_typed(typed)
    assert (refusal.value.status_code, refusal.value.detail['code']) == (400, 'code_format')
