# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-SI-4: a person changes their own password."""
import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password

from workers.models import Account
from workers.services import own_password

from .helpers import PASSWORD, PASSWORD_URL, USER_URL, browser, make_user, sign_in

pytestmark = pytest.mark.django_db

NEW = 'a-brand-new-passphrase-42'


def change(client, current=PASSWORD, new=NEW):
    return client.post(PASSWORD_URL, {'current_password': current, 'new_password': new}, format='json')


def test_change_keeps_this_session_ends_the_others_and_clears_the_flag():
    """UR-SI-4: 204; this session stays, another session of the account ends, the forced change is cleared."""
    user = make_user('ann', must_change=True)
    mine, other = sign_in(user), sign_in(user)

    assert change(mine).status_code == 204

    assert mine.get(USER_URL).status_code == 200
    assert other.get(USER_URL).status_code == 401
    assert mine.get(USER_URL).json()['must_change_password'] is False
    user.refresh_from_db()
    assert user.check_password(NEW)


def test_wrong_current_password_is_400_and_limited_per_account():
    """UR-SI-4: a wrong current password is a coded 400; the 11th try in 5 minutes is 429."""
    user = make_user('ann')
    client = sign_in(user)
    for _ in range(10):
        response = change(client, current='not-the-password-1')
        assert (response.status_code, response.json()['code']) == (400, 'wrong_password')
    response = change(client)
    assert (response.status_code, response.json()['code']) == (429, 'too_many_attempts')
    user.refresh_from_db()
    assert user.check_password(PASSWORD)


def test_the_new_password_must_pass_the_rule_and_differ():
    """UR-SI-4, UR-AC-5: the shared password rule applies, and the new password must differ."""
    client = sign_in(make_user('ann'))
    assert 'new_password' in change(client, new='short').json()
    assert change(client, new=PASSWORD).json()['new_password'] == ['The new password must differ from the current one.']


@pytest.mark.parametrize('between', [
    pytest.param({'password': make_password('reset-by-an-admin-77')}, id='reset'),
    pytest.param({'is_active': False}, id='deactivated'),
])
def test_a_change_in_between_is_409_and_writes_nothing(mocker, between):
    """UR-SI-4: when the stored hash is no longer the verified one (a reset), or the account was
    deactivated, between the check and the write, the answer is 409 and nothing is written."""
    user = make_user('ann', must_change=True)
    client = sign_in(user)
    stored = get_user_model().objects.get(pk=user.pk).password
    real_make = own_password.make_password

    def change_meanwhile(raw):
        get_user_model().objects.filter(pk=user.pk).update(**between)
        return real_make(raw)

    mocker.patch.object(own_password, 'make_password', side_effect=change_meanwhile)

    response = change(client)

    assert (response.status_code, response.json()['code']) == (409, 'password_changed')
    user.refresh_from_db()
    assert user.password == between.get('password', stored)
    assert Account.objects.get(user=user).must_change_password is True


def test_it_needs_a_session_json_and_csrf():
    """UR-SI-4: anonymous is 401, a token-less CSRF failure is 403, form data is 415."""
    user = make_user('ann')
    assert browser().post(PASSWORD_URL, {'current_password': PASSWORD, 'new_password': NEW}, format='json'
                          ).status_code == 401
    client = sign_in(user)
    assert client.post(PASSWORD_URL, {'current_password': PASSWORD, 'new_password': NEW}).status_code == 415
    client.credentials()  # drop the CSRF header
    assert change(client).status_code == 403
