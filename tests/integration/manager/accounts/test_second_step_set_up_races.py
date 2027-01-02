# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Another request of the same account gets in between while the phone code is set up or turned off."""
import pytest
from django.contrib.sessions.models import Session

from workers import auth_backend
from workers.models import BackupCode, SecondStep
from workers.services.second_step import secret_box, set_up, state

from .helpers import PASSWORD, USER_URL, make_user, sign_in
from .second_step_helpers import (
    STATE_URL, code_now, confirm, refused, same_browser, sign_in_with_code, start_set_up, turn_on,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def ann():
    return make_user('ann')


def post(client, name, **body):
    return client.post(f'{STATE_URL}{name}/', body, format='json')


def secret_of(user):
    """The secret the account's codes are made from, or ``None`` while it is off."""
    row = SecondStep.objects.filter(user=user).first()
    return secret_box.unseal(user.pk, row.secret) if row else None


@pytest.mark.parametrize('module, name', [(set_up, 'confirm'), (state, 'turn_on')],
                         ids=['before-it-is-read', 'before-it-is-written'])
def test_signed_out_while_confirm_runs_turns_nothing_on(ann, mocker, module, name):
    """Nobody would see the paper codes. Our own refusal arrives, not Django's for a session that is gone."""
    client = sign_in(ann)
    secret = start_set_up(client)
    real = getattr(module, name)

    def sign_out_first(*args):
        Session.objects.all().delete()
        return real(*args)

    mocker.patch.object(module, name, side_effect=sign_out_first)

    assert refused(confirm(client, secret)) == (409, 'second_step_changed')
    assert secret_of(ann) is None and not BackupCode.objects.exists()


def test_a_request_beside_confirm_stays_signed_in(ann, mocker):
    """It read the session before and the account after: a 401 would take the page, and the codes, away."""
    client = sign_in(ann)
    secret, twin = start_set_up(client), same_browser(client)
    real, answers = auth_backend.SessionModelBackend.get_user, []

    def confirm_first(self, user_id):
        if not answers:
            answers.append(None)
            answers[0] = confirm(twin, secret).status_code
        return real(self, user_id)

    mocker.patch.object(auth_backend.SessionModelBackend, 'get_user', confirm_first)
    assert client.get(USER_URL).status_code == 200
    assert answers == [200]
    assert client.get(USER_URL).status_code == 200


def test_start_that_was_held_up_does_not_undo_confirm(ann, mocker):
    """Its password check takes longer than a whole confirm of the same browser: the session lives, it is on."""
    client = sign_in(ann)
    secret, twin = start_set_up(client), same_browser(client)
    real = set_up.hash_matches

    def confirm_first(*args):
        assert confirm(twin, secret).status_code == 200
        return real(*args)

    mocker.patch.object(set_up, 'hash_matches', side_effect=confirm_first)
    assert refused(post(client, 'start', password=PASSWORD)) == (400, 'code_required')
    assert client.get(USER_URL).status_code == 200 and secret_of(ann) == secret


def test_off_with_the_old_phone_while_the_phone_is_replaced(ann, mocker):
    """The other browser is signed out by then: nothing is turned off."""
    paper = turn_on(ann)
    client, other = sign_in_with_code(ann), sign_in_with_code(ann)
    secret = start_set_up(client, code=paper[0])
    SecondStep.objects.update(last_used_step=0)
    real = set_up.hash_matches

    def confirm_first(*args):
        assert confirm(client, secret).status_code == 200
        return real(*args)

    mocker.patch.object(set_up, 'hash_matches', side_effect=confirm_first)
    assert refused(post(other, 'off', password=PASSWORD, code=code_now())) == (409, 'second_step_changed')
    assert secret_of(ann) == secret
