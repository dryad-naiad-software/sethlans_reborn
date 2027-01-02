# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Signing in with the second step on: the password alone reaches nothing, the code finishes it."""
import time
import uuid

import pytest
from django.contrib.sessions.models import Session
from rest_framework.test import APIClient

from sethlans_manager import upload_auth
from sethlans_manager.upload_refusals import Unauthorized
from workers.models import Account, AccountApproval, SecondStep
from workers.services import login_limits
from workers.services.second_step import backup_codes, half_sign_in, secret_box, state
from workers.views import auth_session

from .helpers import USER_URL, browser, make_user
from .second_step_helpers import (
    CODE_URL, SECRET, code_now, half_signed_in, phone_code, refused, send_code, send_password, sign_in_with_code,
    turn_on, wrong_code,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def ann():
    return make_user('ann')


@pytest.fixture
def paper(ann):
    """The paper codes of ``ann``, whose second step is on."""
    return turn_on(ann)


def key_of(client):
    return client.cookies['sessionid'].value


def change_started(client, seconds):
    """Move the start of the half-finished sign-in by ``seconds``."""
    session = client.session
    session[half_sign_in.SESSION_KEY] = {
        **session[half_sign_in.SESSION_KEY], 'started': time.time() + seconds}
    session.save()


def test_the_password_alone_is_a_refusal_that_signs_nobody_in(ann, paper):
    """403, so a client that does not know the step stays outside; the two numbers are numbers."""
    client = browser()
    before = int(time.time())
    response = send_password(client, 'ann')
    answer = response.json()
    assert response.status_code == 403
    assert before <= answer.pop('manager_time') <= time.time()
    assert answer == {'code': 'second_step_required', 'detail': 'Enter the code from your phone.', 'expires_in': 300}
    assert list(client.session.keys()) == [half_sign_in.SESSION_KEY]


@pytest.mark.parametrize('path', [
    USER_URL, '/api/projects/', '/api/auth/second-step/', f'/media/assets/{uuid.uuid4()}/a.png', '/api/docs/',
    '/api/schema/',
], ids=['user', 'projects', 'second-step', 'media', 'docs', 'schema'])
def test_the_password_alone_reaches_no_route_and_no_file(ann, paper, path):
    """The half-finished sign-in is an anonymous session, also for an admin."""
    ann.is_staff = ann.is_superuser = True
    ann.save()
    assert half_signed_in(ann).get(path).status_code in (401, 403)


def test_the_password_alone_cannot_start_a_large_upload(ann, paper):
    """The check before the body is read has a code path of its own."""
    def judged(client):
        cookie, token = f'sessionid={key_of(client)}', client.cookies['csrftoken'].value
        error, lookup = upload_auth.judge_headers('/api/assets/', {'COOKIE': cookie, 'X_CSRFTOKEN': token})
        assert error is None
        return lookup.find()

    assert isinstance(judged(half_signed_in(ann)), Unauthorized)
    assert judged(sign_in_with_code(ann)) is None


@pytest.mark.parametrize('must_change', [False, True])
def test_the_right_code_signs_in_under_a_new_session(ann, paper, must_change):
    """The answer is that of every sign-in; a password change that is due still comes after both steps."""
    Account.objects.filter(user=ann).update(must_change_password=must_change)
    client = half_signed_in(ann)
    half_key = key_of(client)

    response = send_code(client, code_now())

    assert response.status_code == 200
    assert response.json()['must_change_password'] is must_change
    assert client.get(USER_URL).json() == response.json()
    assert response['Cache-Control'] == 'private, no-store'
    assert key_of(client) != half_key and not Session.objects.filter(session_key=half_key).exists()
    assert half_sign_in.SESSION_KEY not in client.session
    assert client.get('/api/projects/').status_code == (403 if must_change else 200)


@pytest.mark.parametrize('seconds', [-301, 60], ids=['too-old', 'from-the-future'])
def test_a_half_finished_sign_in_ends_after_five_minutes(ann, paper, seconds):
    """A right code does not help, and the record is gone."""
    client = half_signed_in(ann)
    change_started(client, seconds)
    assert refused(send_code(client, code_now())) == (401, 'sign_in_expired')
    assert not Session.objects.exists()
    assert SecondStep.objects.get(user=ann).last_used_step == 0


def test_a_code_without_a_password_before_it_is_refused(ann, paper):
    """Also in a browser where somebody is signed in, who stays signed in."""
    assert refused(send_code(browser(), code_now())) == (401, 'sign_in_expired')
    client = sign_in_with_code(ann)
    assert refused(send_code(client, paper[0])) == (401, 'sign_in_expired')
    assert client.get(USER_URL).status_code == 200


def new_password(user):
    user.set_password('another-long-passphrase-7')
    user.save()


def switch_off(user):
    user.is_active = False
    user.save()


def replace(user):
    state.clear(user.pk)
    turn_on(user)


@pytest.mark.parametrize('change', [
    new_password, switch_off, replace, lambda user: state.clear(user.pk), lambda user: user.delete(),
    lambda user: Account.objects.filter(user=user).update(approval=AccountApproval.PENDING),
], ids=['new-password', 'switched-off', 'replaced', 'turned-off', 'deleted', 'not-approved'])
def test_a_change_between_the_two_steps_ends_the_sign_in(ann, paper, change):
    """What was right when the password was typed must still be right; the code is not used up."""
    client = half_signed_in(ann)
    change(ann)
    assert refused(send_code(client, code_now())) == (401, 'sign_in_expired')
    assert not SecondStep.objects.exclude(last_used_step=0).exists()
    assert client.get(USER_URL).status_code == 401
    assert not login_limits.by_address._attempts  # no code was checked, so nothing counts


@pytest.mark.parametrize('on_before, name, change', [
    pytest.param(False, 'ensure_account', turn_on, id='turned-on'),
    pytest.param(True, 'start_session', lambda user: state.clear(user.pk), id='turned-off'),
])
def test_a_change_after_the_check_leaves_no_living_session(ann, mocker, on_before, name, change):
    """The session carries the mark that was read with what was checked, so it is over at once."""
    client = browser()
    if on_before:
        turn_on(ann)
        client = half_signed_in(ann)
    real = getattr(auth_session, name)

    def change_first(*args):
        change(ann)
        return real(*args)

    mocker.patch.object(auth_session, name, side_effect=change_first)

    response = send_code(client, code_now()) if on_before else send_password(client, 'ann')

    assert response.status_code == 200
    assert client.get(USER_URL).status_code == 401


def test_a_phone_code_signs_in_once(ann, paper):
    """The same code a second time is a wrong one, until the manager's clock was set back."""
    code = code_now()
    assert send_code(half_signed_in(ann), code).status_code == 200
    assert refused(send_code(half_signed_in(ann), code)) == (401, 'wrong_code')
    SecondStep.objects.update(last_used_step=int(time.time() + 3600) // 30)
    assert send_code(half_signed_in(ann), code_now()).status_code == 200


def test_a_paper_code_signs_in_once(ann, paper):
    """With the text for paper codes; the others still work."""
    typed = paper[0].lower().replace('-', ' ')
    assert send_code(half_signed_in(ann), typed).status_code == 200
    again = send_code(half_signed_in(ann), paper[0])
    assert refused(again) == (401, 'wrong_code')
    assert again.json()['detail'] == 'That code is not right, or it was used already.'
    assert send_code(half_signed_in(ann), paper[1]).status_code == 200
    assert backup_codes.count_left(ann.pk) == 8


def test_an_unreadable_secret_refuses_phone_codes_and_never_skips_them(ann, paper):
    """After the manager's key file was replaced only paper codes work; the tries are not held against the person."""
    SecondStep.objects.filter(user=ann).update(secret=secret_box.seal(ann.pk + 1, SECRET))
    client = half_signed_in(ann)
    for _ in range(12):
        assert refused(send_code(client, code_now())) == (409, 'second_step_unreadable')
    assert client.get(USER_URL).status_code == 401
    assert send_code(client, paper[0]).status_code == 200


def test_after_a_wrong_code_the_right_one_signs_in(ann, paper):
    """A wrong code leaves the half-finished sign-in as it was."""
    client = half_signed_in(ann)
    wrong = send_code(client, wrong_code())
    assert refused(wrong) == (401, 'wrong_code')
    assert wrong.json()['detail'] == 'That code is not right. Use the newest one from your phone.'
    assert 'sessionid' not in wrong.cookies
    assert refused(send_code(client, phone_code(time.time() - 90))) == (401, 'wrong_code')
    assert send_code(client, code_now()).status_code == 200


@pytest.mark.parametrize('body', [{}, {'code': None}, {'code': 5}, {'code': ' '}, {'code': ['1']}],
                         ids=['missing', 'null', 'number', 'blank', 'list'])
def test_what_is_no_code_is_a_coded_refusal_and_not_counted(ann, paper, body):
    """``code`` is the key of every refusal, so the field of that name never has a field error."""
    client = half_signed_in(ann)
    response = client.post(CODE_URL, body, format='json')
    assert refused(response) == (400, 'code_format')
    assert isinstance(response.json()['detail'], str)
    assert not login_limits.by_address._attempts


def test_the_other_keys_are_strict_and_the_token_is_checked(ann, paper):
    """An unknown key and a ``remember`` that is no boolean are field errors; without the CSRF token it is 403."""
    client = half_signed_in(ann)
    assert set(send_code(client, code_now(), other=1).json()) == {'other'}
    assert set(send_code(client, code_now(), remember='yes').json()) == {'remember'}
    assert refused(send_code(APIClient(enforce_csrf_checks=True), code_now())) == (403, 'csrf_failed')
