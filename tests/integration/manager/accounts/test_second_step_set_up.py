# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A person turns their own phone code on, replaces the phone, makes new paper codes and turns it off."""
import base64
import time

import pytest
from django.contrib.sessions.models import Session

from workers.models import BackupCode, ClientPairingCode, ClientToken, KnownComputer, SecondStep
from workers.services import client_pairing, login_limits
from workers.services.second_step import secret_box, set_up, state
from workers.services.second_step.session_mark import SESSION_MARK_KEY

from .helpers import PASSWORD, PASSWORD_URL, USER_URL, client_token_client, make_user, sign_in
from .second_step_helpers import (
    SECRET, STATE_URL, code_now, confirm, half_signed_in, phone_code, refused, remember_computer, send_code,
    sign_in_with_code, start_set_up, turn_on, wrong_code,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def ann():
    return make_user('ann')


def post(client, name, **body):
    return client.post(f'{STATE_URL}{name}/', body, format='json')


def key_of(client):
    return client.cookies['sessionid'].value


def secret_of(user):
    """The secret the account's codes are made from, or ``None`` while it is off."""
    row = SecondStep.objects.filter(user=user).first()
    return secret_box.unseal(user.pk, row.secret) if row else None


def waiting(client):
    return set_up.SESSION_KEY in client.session


def change_waiting(client, **values):
    session = client.session
    session[set_up.SESSION_KEY] = {**session[set_up.SESSION_KEY], **values}
    session.save()


def test_turning_it_on_from_start_to_the_first_sign_in(ann):
    """``start/`` stores nothing in the account; ``confirm/`` turns it on and gives ten codes that work."""
    client, other = sign_in(ann), sign_in(ann)
    key, end = key_of(client), Session.objects.get(session_key=key_of(client)).expire_date

    started = post(client, 'start', password=PASSWORD)

    answer = started.json()
    plain = answer['key'].replace(' ', '')
    assert answer['uri'] == f'otpauth://totp/Sethlans%3Aann?secret={plain}&issuer=Sethlans'
    assert (len(plain), answer['expires_in']) == (32, 600) and {len(row) for row in answer['qr']} == {len(answer['qr'])}
    assert client.get(STATE_URL).json()['on'] is False and other.get(USER_URL).status_code == 200
    assert plain not in str(dict(client.session.items()))  # it waits encrypted

    secret = start_set_up(client)  # a second start takes the place of the first
    first_code = phone_code(time.time(), secret)
    confirmed = post(client, 'confirm', code=first_code)

    assert confirmed.status_code == 200, confirmed.content
    codes = confirmed.json()['backup_codes']
    assert len(set(codes)) == 10
    assert started['Cache-Control'] == confirmed['Cache-Control'] == 'private, no-store'
    assert 'sessionid' not in confirmed.cookies and key_of(client) == key
    assert Session.objects.get(session_key=key).expire_date == end
    assert client.get(STATE_URL).json()['on'] is True and not waiting(client)
    assert other.get(USER_URL).status_code == 401
    half = half_signed_in(ann)
    assert refused(send_code(half, first_code)) == (401, 'wrong_code')  # used up by confirm
    assert send_code(half, codes[0]).status_code == 200


def test_a_long_name_is_cut_and_written_safely(ann):
    """A very long name would make the picture too dense for a phone."""
    what = set_up._what_to_scan('\u00e9&' * 100, SECRET)
    assert what['uri'].startswith('otpauth://totp/Sethlans%3A' + '%C3%A9%26' * 20 + '?secret=')


@pytest.mark.parametrize('name', ['start', 'backup-codes', 'off'])
def test_a_wrong_password_is_400_and_counted(ann, name):
    """Never 401, which the web app takes for a lost session; the eleventh try is refused, right or not."""
    turn_on(ann)
    client = sign_in_with_code(ann)
    for _ in range(10):
        assert refused(post(client, name, password='not-the-password-1', code=code_now())) == (400, 'wrong_password')
    assert refused(post(client, name, password=PASSWORD, code=code_now())) == (429, 'too_many_attempts')
    assert client.get(USER_URL).status_code == 200 and secret_of(ann) == SECRET


@pytest.mark.parametrize('name, missing', [
    ('start', 'code_required'), ('backup-codes', 'code_format'), ('off', 'code_format')])
def test_while_it_is_on_the_password_alone_is_not_enough(ann, name, missing):
    """Each change needs a code too, and a wrong one counts as at sign-in."""
    turn_on(ann)
    client = sign_in_with_code(ann)
    marked = key_of(client)
    assert refused(post(client, name, password=PASSWORD)) == (400, missing)
    for _ in range(10):
        assert refused(post(client, name, password=PASSWORD, code=wrong_code())) == (400, 'wrong_code')
    assert refused(post(client, name, password=PASSWORD, code=code_now())) == (429, 'too_many_attempts')
    assert secret_of(ann) == SECRET and not waiting(client)
    assert key_of(client) == marked and client.get(USER_URL).status_code == 200


def test_a_new_phone_takes_the_place_of_the_old_one(ann):
    """Until ``confirm/`` the old one works; then its codes, the old paper codes and the computers are worth nothing."""
    old = turn_on(ann)
    client, other = sign_in_with_code(ann), sign_in_with_code(ann, remember=True)
    secret = start_set_up(client, code=old[0])
    assert secret_of(ann) == SECRET

    response = confirm(client, secret)

    assert response.status_code == 200
    assert secret_of(ann) == secret != SECRET
    assert SecondStep.objects.get(user=ann).last_used_step > 0
    assert (client.get(USER_URL).status_code, other.get(USER_URL).status_code) == (200, 401)
    assert not KnownComputer.objects.exists()
    half = half_signed_in(ann)
    for dead in (code_now(), old[1]):
        assert refused(send_code(half, dead)) == (401, 'wrong_code')
    assert send_code(half, response.json()['backup_codes'][3]).status_code == 200


@pytest.mark.parametrize('name', ['confirm', 'off'])
def test_editors_stay_connected_and_unused_pairing_codes_go(ann, name):
    """A pairing code made before the change would give a lasting connection after it."""
    client_token_client(ann, 'blender')
    client = sign_in(ann)
    if name == 'off':
        turn_on(ann)
        client = sign_in_with_code(ann)
    secret = start_set_up(client) if name == 'confirm' else None
    client_pairing.create_code(ann, 'blender')
    remember_computer(ann)
    SecondStep.objects.update(last_used_step=0)

    response = confirm(client, secret) if secret else post(client, 'off', password=PASSWORD, code=code_now())

    assert response.status_code in (200, 204)
    assert ClientToken.objects.filter(user=ann).count() == 1
    assert not ClientPairingCode.objects.filter(used_at__isnull=True).exists()
    assert not KnownComputer.objects.exists()


def test_new_paper_codes_replace_the_old_ones_and_end_no_session(ann):
    """A paper code is proof enough, and it is one of those that go."""
    old = turn_on(ann)
    client, other = sign_in_with_code(ann), sign_in_with_code(ann)
    response = post(client, 'backup-codes', password=PASSWORD, code=old[0])
    assert response.status_code == 200 and response['Cache-Control'] == 'private, no-store'
    new = response.json()['backup_codes']
    assert len(new) == 10 and not set(new) & set(old)
    assert BackupCode.objects.filter(user=ann, used_at__isnull=True).count() == 10
    assert (client.get(USER_URL).status_code, other.get(USER_URL).status_code) == (200, 200)
    assert refused(post(client, 'backup-codes', password=PASSWORD, code=old[1])) == (400, 'wrong_code')


def test_turning_it_off_keeps_only_the_session_that_asks(ann):
    """Afterwards the password alone signs in, and there is nothing left to change."""
    turn_on(ann)
    client, other = sign_in_with_code(ann), sign_in_with_code(ann)
    SecondStep.objects.update(last_used_step=0)
    response = post(client, 'off', password=PASSWORD, code=code_now())
    assert response.status_code == 204 and 'sessionid' not in response.cookies
    assert (client.get(USER_URL).status_code, other.get(USER_URL).status_code) == (200, 401)
    assert secret_of(ann) is None and not BackupCode.objects.exists()
    sign_in(ann)
    for name in ('off', 'backup-codes'):
        assert refused(post(client, name, password=PASSWORD, code=wrong_code())) == (409, 'second_step_not_on')


def test_an_unreadable_secret_needs_a_paper_code(ann):
    """The way out after the manager's key file was replaced: a paper code starts a new phone."""
    paper = turn_on(ann)
    client = sign_in_with_code(ann)
    SecondStep.objects.update(secret=secret_box.seal(ann.pk + 1, SECRET))
    for name in ('start', 'backup-codes', 'off'):
        assert refused(post(client, name, password=PASSWORD, code=code_now())) == (409, 'second_step_unreadable')
    assert confirm(client, start_set_up(client, code=paper[0])).status_code == 200


@pytest.mark.parametrize('seconds', [601, -60], ids=['too-old', 'from-the-future'])
def test_a_set_up_ends_after_ten_minutes(ann, seconds):
    """A right code does not help, and the waiting secret is removed."""
    client = sign_in(ann)
    secret = start_set_up(client)
    change_waiting(client, started=time.time() - seconds)
    assert refused(confirm(client, secret)) == (409, 'set_up_expired')
    assert not waiting(client) and secret_of(ann) is None


def test_twenty_wrong_codes_end_a_set_up_and_a_new_one_starts_at_zero(ann):
    """Somebody with a copy of the session cannot guess along; a code for another time counts too."""
    client = sign_in(ann)
    assert refused(confirm(client, SECRET)) == (409, 'set_up_expired')  # nothing was started
    secret = start_set_up(client)
    wrong = {phone_code(time.time() + 30 * away, secret) for away in range(-25, 26)}
    bad = next(f'{number:06}' for number in range(100) if f'{number:06}' not in wrong)
    for _ in range(19):
        assert refused(post(client, 'confirm', code=bad)) == (400, 'wrong_code')
    assert refused(confirm(client, secret, away=-240)) == (400, 'clock_differs')
    assert refused(confirm(client, secret)) == (409, 'set_up_expired')
    assert not waiting(client) and secret_of(ann) is None
    assert not login_limits.by_address._attempts  # these tries count nowhere else
    assert confirm(client, start_set_up(client)).status_code == 200


def test_a_wrong_clock_is_named(ann):
    """Otherwise somebody would turn it on and not get in the next time."""
    client = sign_in(ann)
    response = confirm(client, start_set_up(client), away=-240)
    assert refused(response) == (400, 'clock_differs')
    assert response.json()['detail'] == ("The manager's clock and your phone differ by about 4 minutes. "
                                         "Correct the clock, then try again.")
    assert secret_of(ann) is None and waiting(client)


@pytest.mark.parametrize('code', [None, 'ABCD-EFGH-JKMN', '12345'])
def test_only_six_digits_confirm(ann, code):
    """A paper code says nothing about the new phone."""
    client = sign_in(ann)
    start_set_up(client)
    assert refused(post(client, 'confirm', code=code)) == (400, 'code_format')


def test_a_waiting_set_up_does_not_survive_a_new_password(ann):
    """Whoever began it knew only the old one."""
    client = sign_in(ann)
    secret = start_set_up(client)
    body = {'current_password': PASSWORD, 'new_password': 'a-brand-new-passphrase-42'}
    assert client.post(PASSWORD_URL, body, format='json').status_code == 204
    assert refused(confirm(client, secret)) == (409, 'second_step_changed')
    assert secret_of(ann) is None


def test_a_waiting_set_up_does_not_survive_another_change(ann):
    """Turned on and off meanwhile, in the same browser."""
    client = sign_in(ann)
    secret = start_set_up(client)
    turn_on(ann)
    state.clear(ann.pk)
    session = client.session
    ann.account.refresh_from_db()
    session[SESSION_MARK_KEY] = ann.account.session_mark
    session.save()
    assert refused(confirm(client, secret)) == (409, 'second_step_changed')
    assert secret_of(ann) is None


def test_no_log_line_holds_what_setting_up_shows(ann, every_line):
    """On, a new phone, new paper codes and off are in the log with the user id, and nothing of the codes."""
    client = sign_in(ann)
    shown = []
    for code in ({}, None):
        answer = post(client, 'start', password=PASSWORD, **(code if code is not None else {'code': shown[-1]})).json()
        secret = base64.b32decode(answer['key'].replace(' ', ''))
        shown += [answer['key'], answer['key'].replace(' ', ''), answer['uri'], phone_code(time.time(), secret)]
        shown += confirm(client, secret).json()['backup_codes']
    fresh = post(client, 'backup-codes', password=PASSWORD, code=shown[-1]).json()['backup_codes']
    assert post(client, 'off', password=PASSWORD, code=fresh[0]).status_code == 204

    text = '\n'.join(every_line)
    for said in ('turned the phone code on', 'replaced the phone', 'made new paper codes', 'turned their phone code off'):
        assert f'User id={ann.pk} {said}' in text
    assert not [hidden for hidden in (*shown, *fresh, PASSWORD, key_of(client)) if hidden in text]
