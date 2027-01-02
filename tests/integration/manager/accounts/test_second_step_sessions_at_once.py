# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Requests of one account at the same moment as a change of its second step or password.

Real threads with their own connections, on a file SQLite database as in production (on the
other databases the test database itself).
"""
import threading

import pytest
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.db import connections, transaction

from tests.integration.manager.client_token_helpers import PAIRING_URL, fresh_client_limiters  # noqa: F401 - fixture
from tests.integration.manager.sqlite_file_db import sqlite_file_database  # noqa: F401 - fixture
from workers.models import ClientPairingCode
from workers.services import client_pairing, own_password
from workers.services.row_locks import lock_own_rows

from .helpers import PASSWORD, PASSWORD_URL, USER_URL, make_user, sign_in
from .second_step_helpers import turn_on
from .test_lock_and_delete import lock_waiters, wait_until

pytestmark = [pytest.mark.django_db(transaction=True),
              pytest.mark.usefixtures('sqlite_file_database', 'fresh_client_limiters')]
NEW = 'a-brand-new-passphrase-42'


@pytest.fixture(autouse=True)
def certificate(mocker):
    mocker.patch('sethlans_manager.runtime_state.cert_fingerprint', 'AB:CD')


def change_password(client, new=NEW):
    return client.post(PASSWORD_URL, {'current_password': PASSWORD, 'new_password': new}, format='json')


def make_code(client):
    return client.post(PAIRING_URL, {'client_kind': 'blender'}, format='json')


def started(call, results, name):
    """A running thread; its answer, or the exception that ended it, is in ``results[name]``."""
    def run():
        try:
            results[name] = call()
        except Exception as exc:  # shown by the test's own comparison
            results[name] = exc
        finally:
            connections.close_all()
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


@pytest.mark.parametrize('request_, module, name, status, code', [
    pytest.param(make_code, client_pairing, '_new_code', 401, None, id='pairing-code'),
    pytest.param(change_password, own_password, 'make_password', 409, 'second_step_changed', id='own-password'),
])
def test_a_request_let_in_just_before_does_nothing_after_the_change(mocker, request_, module, name, status, code):
    """It waits for the account while the second step is turned on elsewhere: refused, and nothing is written."""
    ann = make_user('ann')
    client = sign_in(ann)
    let_in, results = threading.Event(), {}
    real = getattr(module, name)  # runs after the session was checked and before the transaction

    def once_let_in(*args):
        let_in.set()
        return real(*args)

    mocker.patch.object(module, name, side_effect=once_let_in)
    with transaction.atomic():
        lock_own_rows(get_user_model().objects.filter(pk=ann.pk)).first()
        turn_on(ann)
        thread = started(lambda: request_(client), results, 'answer')
        assert let_in.wait(30)
        if lock_waiters() is not None:  # where the database shows lock waits, prove that it waits
            assert wait_until(lambda: lock_waiters() >= 1, step=0.25)
    thread.join(60)

    assert getattr(results['answer'], 'status_code', results['answer']) == status
    assert results['answer'].json().get('code') == code
    assert not ClientPairingCode.objects.exists()
    ann.refresh_from_db()
    assert ann.check_password(PASSWORD)
    assert 'sessionid' not in results['answer'].cookies


def test_of_two_own_password_changes_at_once_one_wins_and_its_session_lives(mocker):
    """Both checked the old password: one is 204 with a session that works, the other 409 and signed out."""
    ann = make_user('ann')
    clients = {'one': sign_in(ann), 'two': sign_in(ann)}
    barrier, results = threading.Barrier(2), {}
    real_make = own_password.make_password

    def make_then_wait(raw):
        made = real_make(raw)
        barrier.wait(30)
        return made

    mocker.patch.object(own_password, 'make_password', side_effect=make_then_wait)
    threads = [started(lambda c=client, n=name: change_password(c, f'{NEW}-{n}'), results, name)
               for name, client in clients.items()]
    for thread in threads:
        thread.join(60)

    assert {name: getattr(answer, 'status_code', answer) for name, answer in results.items()} in (
        {'one': 204, 'two': 409}, {'one': 409, 'two': 204})
    winner = next(name for name, answer in results.items() if answer.status_code == 204)
    loser = 'two' if winner == 'one' else 'one'
    assert results[loser].json()['code'] == 'password_changed'
    ann.refresh_from_db()
    assert ann.check_password(f'{NEW}-{winner}')
    assert clients[winner].get(USER_URL).status_code == 200
    assert clients[loser].get(USER_URL).status_code == 401
    assert Session.objects.count() == 1
