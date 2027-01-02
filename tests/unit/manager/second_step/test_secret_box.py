# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The stored secret of a phone is encrypted for one manager and one user."""

import pytest

from workers.services.second_step import secret_box

SECRET = b'12345678901234567890'


@pytest.fixture
def warnings_of(mocker):
    """The module's warnings, formatted."""
    warning = mocker.patch.object(secret_box.logger, 'warning')
    return lambda: [call.args[0] % call.args[1:] for call in warning.call_args_list]


def test_the_owner_gets_the_secret_back():
    """The value read from the database gives the same codes as the phone."""
    sealed = secret_box.seal(7, SECRET)
    assert secret_box.unseal(7, sealed) == SECRET
    assert len(sealed) <= 255


@pytest.mark.parametrize('user_pk, other_key, damage', [(8, False, ''), (7, True, ''), (7, False, '\u00e9')],
                         ids=['another-user', 'another-secret-key', 'damaged'])
def test_a_secret_that_does_not_fit_is_an_error_and_is_logged(settings, warnings_of, user_pk, other_key, damage):
    """A stolen or moved row gives no codes; the log names the user once and never the value."""
    sealed = damage + secret_box.seal(7, SECRET)[len(damage):]
    if other_key:
        settings.SECRET_KEY = 'another-key-of-another-manager-0123456789abcdef'

    with pytest.raises(secret_box.SecretUnreadable):
        secret_box.unseal(user_pk, sealed)

    lines = warnings_of()
    assert len(lines) == 1 and f'user id={user_pk} ' in lines[0]
    assert sealed not in lines[0]
