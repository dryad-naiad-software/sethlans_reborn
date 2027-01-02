# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Sign-ins with a code at the same moment as another one, or as a change of the account.

Real threads with their own connections, as in ``test_second_step_sessions_at_once``.
"""
import threading

import pytest
from django.contrib.auth import SESSION_KEY, get_user_model
from django.contrib.auth.hashers import make_password
from django.contrib.sessions.models import Session
from django.db import transaction

from tests.integration.manager.sqlite_file_db import sqlite_file_database  # noqa: F401 - fixture
from workers.models import BackupCode, Notification, SecondStep
from workers.services import login_limits
from workers.services.row_locks import lock_own_rows
from workers.services.second_step import check_code, state

from .helpers import make_user
from .second_step_helpers import code_now, half_signed_in, refused, send_code, turn_on
from .test_lock_and_delete import lock_waiters, wait_until
from .test_second_step_sessions_at_once import started

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures('sqlite_file_database')]


def signed_in_sessions():
    return [row.session_key for row in Session.objects.all() if SESSION_KEY in row.get_decoded()]


def both_at_once(mocker, module, name, clients, code):
    """Send ``code`` from both browsers; they meet before ``module.name`` runs. The answers, sorted."""
    barrier, results = threading.Barrier(2), {}
    real = getattr(module, name)

    def meet_first(*args):
        barrier.wait(30)
        return real(*args)

    mocker.patch.object(module, name, side_effect=meet_first)
    threads = [started(lambda c=client, n=number: refused(send_code(c, code, f'10.0.0.{n}')), results, number)
               for number, client in enumerate(clients)]
    for thread in threads:
        thread.join(60)
    return sorted(results.values(), key=str)


@pytest.mark.parametrize('paper', [False, True], ids=['phone', 'paper'])
def test_of_two_sign_ins_with_one_code_one_gets_in(mocker, paper):
    """Somebody who reads the code along and is just as fast does not get a session of their own."""
    ann = make_user('ann')
    shown = turn_on(ann)
    clients = [half_signed_in(ann), half_signed_in(ann)]
    name = 'record_paper_code' if paper else 'record_phone_code'

    answers = both_at_once(mocker, login_limits, name, clients, shown[0] if paper else code_now())

    assert answers == [(200, None), (401, 'wrong_code')]
    assert len(signed_in_sessions()) == 1
    assert BackupCode.objects.filter(used_at__isnull=False).count() == int(paper)


def new_password(user):
    get_user_model().objects.filter(pk=user.pk).update(password=make_password('another-long-passphrase-7'))


@pytest.mark.parametrize('change', [lambda user: state.clear(user.pk), new_password], ids=['turned-off', 'new-password'])
def test_a_code_that_waits_for_a_change_of_the_account_does_not_sign_in(mocker, change):
    """The sign-in waits for the account while an admin changes it: it ends, and the code is not used up."""
    ann = make_user('ann')
    turn_on(ann)
    client, code = half_signed_in(ann), code_now()
    let_in, results = threading.Event(), {}
    real = login_limits.record_phone_code  # runs before the transaction

    def once_let_in(*args):
        let_in.set()
        return real(*args)

    mocker.patch.object(login_limits, 'record_phone_code', side_effect=once_let_in)
    with transaction.atomic():
        lock_own_rows(get_user_model().objects.filter(pk=ann.pk)).first()
        change(ann)
        thread = started(lambda: refused(send_code(client, code)), results, 'answer')
        assert let_in.wait(30)
        if lock_waiters() is not None:  # where the database shows lock waits, prove that it waits
            assert wait_until(lambda: lock_waiters() >= 1, step=0.25)
    thread.join(60)

    assert results['answer'] == (401, 'sign_in_expired')
    assert signed_in_sessions() == []
    assert not SecondStep.objects.exclude(last_used_step=0).exists()


def test_two_blocked_tries_at_once_raise_one_alert(mocker):
    """Both are refused, and the alert is in the database although the requests were."""
    ann = make_user('ann')
    turn_on(ann)
    clients = [half_signed_in(ann), half_signed_in(ann)]
    for _ in range(login_limits.MAX_ATTEMPTS):
        login_limits.by_phone_code.check_and_record(ann.pk)

    answers = both_at_once(mocker, check_code, 'raise_sign_in_guessing', clients, code_now())

    assert answers == [(429, 'too_many_attempts')] * 2
    assert Notification.objects.filter(kind='sign_in_guessing', user=ann).count() == 1
