# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Not a test module. Accounts with the second step on, and signing in with a code.
"""
import base64
import time

from django.utils import timezone

from workers.models import KnownComputer, SecondStep
from workers.services.second_step import backup_codes, secret_box, session_mark, totp

from .helpers import LOGIN_URL, PASSWORD, browser

SECRET = b'12345678901234567890'
STATE_URL = '/api/auth/second-step/'
CODE_URL = '/api/auth/login/second-step/'


def turn_on(user, *, secret=SECRET, last_used_step=0):
    """Turn the second step on for ``user`` with a known secret; returns the paper codes as shown."""
    SecondStep.objects.create(user=user, secret=secret_box.seal(user.pk, secret), last_used_step=last_used_step,
                              turned_on_at=timezone.now())
    session_mark.renew(user.pk)
    return backup_codes.replace_set(user.pk)


def phone_code(seconds, secret=SECRET):
    """The code the phone shows at this Unix time."""
    return totp.code_at(secret, totp.step_at(seconds))


def remember_computer(user, token_hash='a' * 64):
    """A remembered computer of ``user``."""
    user.refresh_from_db()
    now = timezone.now()
    return KnownComputer.objects.create(
        user=user, token_hash=token_hash, mark=session_mark.mark_of(user), browser='Firefox on Windows',
        password_state=user.get_session_auth_hash(), created_at=now, last_used_at=now)


def code_now():
    """A right phone code for this moment."""
    return phone_code(time.time())


def wrong_code():
    """Six digits that are no code of these minutes."""
    near = {phone_code(time.time() + 30 * away) for away in range(-4, 5)}
    return next(code for code in ('000000', '111111', '222222', *map(str, range(300000, 300010))) if code not in near)


def send_password(client, username, **extra):
    """The first step of a sign-in."""
    return client.post(LOGIN_URL, {'username': username, 'password': PASSWORD}, format='json', **extra)


def send_code(client, code, address='127.0.0.1', **body):
    """The second step of a sign-in, from ``address``."""
    return client.post(CODE_URL, {'code': code, **body}, format='json', REMOTE_ADDR=address)


def half_signed_in(user):
    """A browser after the right password, asked for the code."""
    client = browser()
    response = send_password(client, user.username)
    assert (response.status_code, response.json()['code']) == (403, 'second_step_required'), response.content
    return client


def sign_in_with_code(user, client=None, **body):
    """A browser signed in with password and phone code; any number of times within one 30-second step."""
    SecondStep.objects.filter(user=user).update(last_used_step=0)
    client = client or half_signed_in(user)
    response = send_code(client, code_now(), **body)
    assert response.status_code == 200, response.content
    client.credentials(HTTP_X_CSRFTOKEN=client.cookies['csrftoken'].value)  # sign in rotates the token
    return client


def refused(response):
    """``(status, code)`` of an answer."""
    return response.status_code, response.json().get('code')


def start_set_up(client, **body):
    """``start/`` with the password; returns the new phone's secret."""
    response = client.post(f'{STATE_URL}start/', {'password': PASSWORD, **body}, format='json')
    assert response.status_code == 200, response.content
    return base64.b32decode(response.json()['key'].replace(' ', ''))


def confirm(client, secret, away=0):
    """``confirm/`` with the code the new phone shows, ``away`` seconds from now."""
    return client.post(f'{STATE_URL}confirm/', {'code': phone_code(time.time() + away, secret)}, format='json')


def same_browser(client):
    """A second client with the cookies of ``client``, for a request beside another one."""
    twin = browser()
    for name, cookie in client.cookies.items():
        twin.cookies[name] = cookie.value
    twin.credentials(HTTP_X_CSRFTOKEN=twin.cookies['csrftoken'].value)
    return twin
