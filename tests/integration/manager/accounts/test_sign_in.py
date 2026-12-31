# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-SI-1 (sign in), UR-SI-2 (sign out), UR-SI-6 (coded refusals)."""
import pytest
from django.contrib.auth.hashers import check_password as real_check_password
from django.contrib.auth.hashers import make_password as real_make_password

from workers.models import Account, AccountApproval

from .helpers import LOGIN_URL, PASSWORD, USER_URL, browser, make_user, make_worker_user, sign_in

pytestmark = pytest.mark.django_db


def post(client, username, password, **extra):
    return client.post(LOGIN_URL, {'username': username, 'password': password}, format='json', **extra)


def test_sign_in_is_csrf_checked_with_a_coded_refusal():
    """UR-SI-1, UR-SI-6: a sign in without the CSRF token is 403 csrf_failed and no session starts."""
    make_user('ann')
    from rest_framework.test import APIClient
    response = post(APIClient(enforce_csrf_checks=True), 'ann', PASSWORD)
    assert response.status_code == 403
    assert response.json()['code'] == 'csrf_failed'
    assert response.json()['detail']


def test_sign_in_takes_json_only():
    """UR-SI-1: a form-encoded body is 415."""
    make_user('ann')
    response = browser().post(LOGIN_URL, {'username': 'ann', 'password': PASSWORD})
    assert response.status_code == 415


def test_answer_and_user_view_carry_the_role_fields():
    """UR-SI-1: sign in and GET auth/user/ gain is_admin, may_send_unreal and must_change_password."""
    user = make_user('ann', must_change=True)
    Account.objects.filter(user=user).update(may_send_unreal=True)
    client = browser()
    answer = post(client, 'ann', PASSWORD)
    assert answer.status_code == 200
    expected = {'username': 'ann', 'is_staff': False, 'is_admin': False,
                'may_send_unreal': True, 'must_change_password': True,
                'new_project_mode': 'guided'}
    assert answer.json() == expected
    assert client.get(USER_URL).json() == expected


def test_admin_is_admin_and_a_missing_account_row_is_made_at_sign_in():
    """UR-AC-1, UR-SI-1: an admin made by createsuperuser has no row; sign in makes it."""
    admin = make_user('boss', staff=True, account=False)
    answer = post(browser(), 'boss', PASSWORD)
    assert answer.json()['is_admin'] is True
    assert Account.objects.get(user=admin).username_key == 'boss'


@pytest.mark.parametrize('right_password, status, code', [
    pytest.param(True, 403, 'waiting_for_approval', id='right-password'),
    pytest.param(False, 401, 'invalid_credentials', id='wrong-password'),
])
def test_pending_account(right_password, status, code):
    """UR-SI-1: pending is 403 waiting_for_approval only with the right password, else the plain 401."""
    make_user('eve', active=False, approval=AccountApproval.PENDING)
    response = post(browser(), 'eve', PASSWORD if right_password else 'wrong-password-1')
    assert (response.status_code, response.json()['code']) == (status, code)
    assert response.json()['detail']


def test_deactivated_account_is_the_plain_401():
    """UR-SI-1: a deactivated (approved) account gets the plain 401, with the right password too."""
    make_user('dan', active=False)
    response = post(browser(), 'dan', PASSWORD)
    assert (response.status_code, response.json()['code']) == (401, 'invalid_credentials')


@pytest.mark.parametrize('username, password', [
    pytest.param('ann', PASSWORD, id='right'),
    pytest.param('ann', 'wrong-password-1', id='wrong'),
    pytest.param('nobody', PASSWORD, id='unknown-user'),
    pytest.param('eve', PASSWORD, id='pending-right'),
    pytest.param('eve', 'wrong-password-1', id='pending-wrong'),
    pytest.param('dan', PASSWORD, id='deactivated'),
    pytest.param('worker_box', PASSWORD, id='worker-service-user'),
    pytest.param('', '', id='empty'),
    pytest.param(None, None, id='missing-keys'),
])
def test_exactly_one_password_hash_on_every_path(mocker, username, password):
    """UR-SI-1: one password hash runs, whether or not the name exists (a check, or a made hash of the same cost)."""
    make_user('ann')
    make_user('eve', active=False, approval=AccountApproval.PENDING)
    make_user('dan', active=False)
    make_worker_user()
    check = mocker.patch('workers.services.sign_in.check_password', wraps=real_check_password)
    make = mocker.patch('workers.services.sign_in.make_password', wraps=real_make_password)
    body = {} if username is None else {'username': username, 'password': password}

    browser().post(LOGIN_URL, body, format='json')

    assert check.call_count + make.call_count == 1


def test_attempts_are_counted_before_the_hash_per_address(mocker):
    """UR-SI-1: the 11th attempt of one address is 429 too_many_attempts and runs no hash."""
    make_user('ann')
    for number in range(10):
        assert post(browser(), f'name{number}', 'x', REMOTE_ADDR='10.1.1.1').status_code == 401
    check = mocker.patch('workers.services.sign_in.check_password', wraps=real_check_password)
    response = post(browser(), 'ann', PASSWORD, REMOTE_ADDR='10.1.1.1')
    assert (response.status_code, response.json()['code']) == (429, 'too_many_attempts')
    check.assert_not_called()


def test_right_sign_ins_are_not_counted():
    """UR-SI-1: the counts hold failures only, so 11 right sign-ins from one address in a row all succeed."""
    make_user('ann')
    for _ in range(11):
        assert post(browser(), 'ann', PASSWORD, REMOTE_ADDR='10.3.3.3').status_code == 200


def test_sign_out_needs_only_a_session():
    """UR-SI-2: any signed-in user signs out; without a session it is 401."""
    ann = make_user('ann')
    client = sign_in(ann)
    assert client.post('/api/auth/logout/').status_code == 200
    assert client.get(USER_URL).status_code == 401
    assert browser().post('/api/auth/logout/').status_code == 401


def test_an_active_user_whose_account_is_not_approved_is_not_signed_in():
    """UR-SI-1: defence in depth, an active user with a pending account gets the pending answer, no session."""
    user = make_user('eve', approval=AccountApproval.PENDING)
    client = browser()
    response = post(client, 'eve', PASSWORD)
    assert (response.status_code, response.json()['code']) == (403, 'waiting_for_approval')
    assert client.get(USER_URL).status_code == 401
    assert user.is_active


def test_an_out_of_date_hash_is_upgraded_at_sign_in(settings):
    """UR-SI-1: a right password with an old hash (fewer iterations) is stored again with the current one."""
    settings.PASSWORD_HASHERS = ['django.contrib.auth.hashers.PBKDF2PasswordHasher',
                                 'django.contrib.auth.hashers.MD5PasswordHasher']
    user = make_user('ann')
    old = real_make_password(PASSWORD, hasher='md5')
    type(user).objects.filter(pk=user.pk).update(password=old)

    client = browser()
    assert post(client, 'ann', PASSWORD).status_code == 200
    assert client.get(USER_URL).status_code == 200  # the session survives the new hash

    user.refresh_from_db()
    assert user.password != old and user.password.startswith('pbkdf2_sha256$')
    assert user.check_password(PASSWORD)


def test_a_hash_changed_during_the_check_is_never_overwritten_by_the_upgrade(settings, mocker):
    """UR-SI-1: another hash written between the check and the upgrade (a reset, an own change) survives;
    the sign in is the plain 401."""
    from workers.services import sign_in as sign_in_service
    settings.PASSWORD_HASHERS = ['django.contrib.auth.hashers.PBKDF2PasswordHasher',
                                 'django.contrib.auth.hashers.MD5PasswordHasher']
    user = make_user('ann')
    model = type(user)
    model.objects.filter(pk=user.pk).update(password=real_make_password(PASSWORD, hasher='md5'))
    other = real_make_password('changed-in-between-77')
    real_matches = sign_in_service.hash_matches

    def matches_then_change(password, encoded, setter=None):
        right = real_matches(password, encoded, setter)
        model.objects.filter(pk=user.pk).update(password=other)
        return right

    mocker.patch.object(sign_in_service, 'hash_matches', side_effect=matches_then_change)

    response = post(browser(), 'ann', PASSWORD)

    assert (response.status_code, response.json()['code']) == (401, 'invalid_credentials')
    user.refresh_from_db()
    assert user.password == other
