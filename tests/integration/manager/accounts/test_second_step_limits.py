# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""How many wrong codes an account and an address get, what admins are told, and what the log holds."""
import logging

import pytest

from workers.models import KnownComputer, Notification
from workers.services import login_limits
from workers.services.second_step import backup_codes, check_code

from .helpers import LOGIN_URL, PASSWORD, browser, make_user, sign_in
from .second_step_helpers import (
    SECRET, code_now, half_signed_in, refused, send_code, sign_in_with_code, turn_on, wrong_code,
)

pytestmark = pytest.mark.django_db
TOO_MANY = (429, 'too_many_attempts')
ACCOUNT_TEXT = 'Too many wrong codes. Use a paper code, or try again later.'
NO_PAPER_CODE = '0000-0000-0000'


@pytest.fixture
def ann():
    return make_user('ann')


@pytest.fixture
def paper(ann):
    """The paper codes of ``ann``, whose second step is on."""
    return turn_on(ann)


@pytest.fixture
def warnings(mocker):
    return mocker.patch.object(check_code.logger, 'warning')


def guess(client, tries, net):
    """Wrong phone codes, each from another address, so only the limits of the account count."""
    for number in range(tries):
        assert refused(send_code(client, wrong_code(), f'10.{net}.0.{number}')) == (401, 'wrong_code')


def alerts():
    return list(Notification.objects.filter(kind='sign_in_guessing'))


def test_the_eleventh_phone_code_is_refused_even_when_it_is_right(ann, paper, warnings):
    """Unchecked and with a text that names the way out; a paper code still signs in. Warning and alert are there."""
    client = half_signed_in(ann)
    guess(client, 10, net=1)
    response = send_code(client, code_now(), '10.1.1.1')
    assert refused(response) == TOO_MANY
    assert response.json()['detail'] == ACCOUNT_TEXT
    assert warnings.call_count == 2  # the tenth wrong code, and the refusal
    (alert,) = alerts()
    assert (alert.user, alert.user_name, alert.link) == (ann, 'ann', '/users')
    assert alert.message == ('ann: many wrong codes after the right password. If that was not them, '
                             'give them a new password.')
    assert send_code(client, paper[0], '10.1.1.1').status_code == 200


def test_thirty_wrong_phone_codes_a_day(ann, paper):
    """Blocked tries do not count for the day; the next after thirty wrong ones is refused, right or not."""
    client = half_signed_in(ann)
    for window in range(3):
        guess(client, 10, net=window)
        if window < 2:
            for number in range(5):
                assert refused(send_code(client, wrong_code(), f'10.9.{window}.{number}')) == TOO_MANY
        login_limits.by_phone_code.clear()  # five minutes later
    response = send_code(client, code_now(), '10.9.9.9')
    assert refused(response) == TOO_MANY and response.json()['detail'] == ACCOUNT_TEXT


def test_ten_wrong_codes_over_a_day_raise_one_alert_without_any_refusal(ann, paper, warnings):
    """Slow guessing that never meets a limit is seen too; a second alert waits until the first is acknowledged."""
    client = half_signed_in(ann)
    for window in range(2):
        guess(client, 5, net=window)
        assert bool(alerts()) is (window == 1)
        login_limits.by_phone_code.clear()
    guess(client, 9, net=3)
    assert (len(alerts()), warnings.call_count) == (1, 1)


def test_wrong_paper_codes_never_lock_the_owner_out(ann, paper):
    """They count by address only: forty from four addresses, then the right one from a fifth."""
    client = half_signed_in(ann)
    for net in range(4):
        for _ in range(10):
            assert refused(send_code(client, NO_PAPER_CODE, f'10.2.0.{net}')) == (401, 'wrong_code')
        assert refused(send_code(client, paper[0], f'10.2.0.{net}')) == TOO_MANY
    assert send_code(client, paper[0], '10.2.0.9').status_code == 200


def test_the_address_limit_has_its_own_text_and_raises_no_alert(ann, paper, warnings):
    """It stops paper codes too, so the text does not send anybody there."""
    for number in range(10):
        browser().post(LOGIN_URL, {'username': f'name{number}', 'password': 'x'}, format='json', REMOTE_ADDR='10.4.0.1')
    client = half_signed_in(ann)
    response = send_code(client, code_now(), '10.4.0.1')
    assert refused(response) == TOO_MANY
    assert response.json()['detail'] == 'Too many login attempts. Try again later.'
    assert not alerts() and not warnings.called


def test_right_codes_are_not_counted(ann, paper):
    """Twelve sign-ins in a row from one address."""
    for _ in range(12):
        sign_in_with_code(ann)


def test_a_new_password_from_an_admin_helps_at_once(ann, paper, django_capture_on_commit_callbacks):
    """The codes tried with the old password no longer stand in the owner's way."""
    guess(half_signed_in(ann), 10, net=5)
    admin = sign_in(make_user('boss', staff=True))
    with django_capture_on_commit_callbacks(execute=True):
        admin.post(f'/api/users/{ann.pk}/reset-password/', {'password': 'another-long-passphrase-7'}, format='json')
    client = browser()
    body = {'username': 'ann', 'password': 'another-long-passphrase-7'}
    assert client.post(LOGIN_URL, body, format='json').status_code == 403
    assert send_code(client, code_now(), '10.5.1.1').status_code == 200


class Lines(logging.Handler):
    """Every log line as text, with its traceback."""

    def __init__(self):
        super().__init__(logging.DEBUG)
        self.text = []

    def emit(self, record):
        self.text.append(self.format(record))


@pytest.fixture
def every_line(monkeypatch):
    """What all loggers write at DEBUG."""
    lines = Lines()
    for name in ('', 'workers', 'sethlans_manager', 'django', 'django.request'):
        logger = logging.getLogger(name)
        monkeypatch.setattr(logger, 'handlers', [lines])
        monkeypatch.setattr(logger, 'level', logging.DEBUG)
    logging.Logger.manager._clear_cache()
    yield lines.text
    logging.Logger.manager._clear_cache()


def test_no_log_line_holds_a_code_a_secret_or_a_cookie(ann, paper, every_line):
    """Signing in, wrong codes and a limit: the lines name the user id and nothing that lets anybody in."""
    client = half_signed_in(ann)
    bad, good = wrong_code(), code_now()
    for number in range(11):
        send_code(client, bad, f'10.6.0.{number}')
    login_limits.reset()
    remembered = sign_in_with_code(ann, remember=True)
    assert send_code(half_signed_in(ann), paper[0]).status_code == 200
    row = KnownComputer.objects.get()
    assert remembered.delete(f'/api/auth/second-step/computers/{row.pk}/').status_code == 204

    text = '\n'.join(every_line)
    for said in (f'User id={ann.pk} signed in with a paper code; 9 left.', 'has a computer remembered',
                 'forgot the remembered computer', '10 wrong phone codes', 'phone codes are refused for now'):
        assert said in text
    plain = paper[0].replace('-', '')
    for hidden in (PASSWORD, bad, good, paper[0], plain, backup_codes.hash_code(ann.pk, plain), SECRET.decode(),
                   row.token_hash, remembered.cookies[f'sethlans_known_{ann.pk}'].value,
                   remembered.cookies['sessionid'].value):
        assert hidden and hidden not in text
