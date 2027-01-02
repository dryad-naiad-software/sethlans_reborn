# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A session belongs to one state of the second step."""
from types import SimpleNamespace

import pytest

from workers.services.second_step.session_mark import SESSION_MARK_KEY, session_fits


def _user(mark):
    return SimpleNamespace(account=SimpleNamespace(session_mark=mark))


@pytest.mark.parametrize('session, user, fits', [
    pytest.param({}, _user(''), True, id='never-used'),
    pytest.param({}, SimpleNamespace(), True, id='no-account'),
    pytest.param({SESSION_MARK_KEY: 'new'}, _user('new'), True, id='same'),
    pytest.param({}, _user('new'), False, id='made-with-the-password-alone'),
    pytest.param({SESSION_MARK_KEY: 'old'}, _user('new'), False, id='made-before-the-change'),
    pytest.param({SESSION_MARK_KEY: 'old'}, SimpleNamespace(), False, id='account-gone'),
])
def test_only_a_session_with_the_accounts_mark_fits(session, user, fits):
    """A session from before the second step was turned on, replaced or turned off is over."""
    assert session_fits(session, user) is fits
