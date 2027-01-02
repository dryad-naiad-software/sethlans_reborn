# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Turning the phone code on at the same moment as another change of the account.

Real threads with their own connections, as in ``test_second_step_sessions_at_once``.
"""
import threading

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.db import transaction

from tests.integration.manager.sqlite_file_db import sqlite_file_database  # noqa: F401 - fixture
from workers.models import BackupCode, KnownComputer, SecondStep
from workers.services import account_admin
from workers.services.row_locks import lock_own_rows
from workers.services.second_step import set_up

from .helpers import USER_URL, make_user, sign_in
from .second_step_helpers import (
    confirm, half_signed_in, refused, same_browser, send_code, sign_in_with_code, start_set_up, turn_on,
)
from .test_lock_and_delete import lock_waiters, wait_until
from .test_second_step_sessions_at_once import started

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures('sqlite_file_database')]
NEW = 'another-long-passphrase-7'


def meet_first(mocker, barrier):
    """Let every ``confirm/`` wait at the barrier: its request has read the session, its transaction is not open yet."""
    real = set_up.confirm

    def wait_then(*args):
        barrier.wait(30)
        return real(*args)

    mocker.patch.object(set_up, 'confirm', side_effect=wait_then)


def test_of_two_confirms_of_one_set_up_one_gives_codes_that_work(mocker):
    """A double click: the codes that were shown are the stored ones."""
    ann = make_user('ann')
    client = sign_in(ann)
    secret, twin = start_set_up(client), same_browser(client)
    meet_first(mocker, threading.Barrier(2))
    results = {}
    threads = [started(lambda c=each: confirm(c, secret), results, name) for name, each in (('a', client), ('b', twin))]
    for thread in threads:
        thread.join(60)
    mocker.stopall()

    answers = sorted(results.values(), key=lambda answer: answer.status_code)
    assert [refused(answer) for answer in answers] == [(200, None), (409, 'set_up_expired')]
    assert BackupCode.objects.count() == 10
    assert send_code(half_signed_in(ann), answers[0].json()['backup_codes'][0]).status_code == 200
    assert client.get(USER_URL).status_code == 200


def test_an_admin_turns_it_off_while_the_person_replaces_the_phone(mocker):
    """No deadlock, and one clear state whoever comes first: off, with nothing of it left."""
    ann, boss = make_user('ann'), make_user('boss', staff=True)
    paper = turn_on(ann)
    client = sign_in_with_code(ann)
    secret = start_set_up(client, code=paper[0])
    barrier = threading.Barrier(2)
    meet_first(mocker, barrier)
    results = {}

    def turn_off():
        barrier.wait(30)
        return account_admin.turn_off_second_step(boss, ann.pk)

    threads = [started(lambda: refused(confirm(client, secret)), results, 'confirm'),
               started(turn_off, results, 'admin')]
    for thread in threads:
        thread.join(60)
    mocker.stopall()

    assert results['admin'] is None
    assert results['confirm'] in ((200, None), (409, 'second_step_changed'))
    for model in (SecondStep, BackupCode, KnownComputer):
        assert not model.objects.exists()
    assert client.get(USER_URL).status_code == 401
    sign_in(ann)


def test_a_new_password_while_confirm_waits_turns_nothing_on(mocker):
    """The set-up was begun with the old password, perhaps by somebody else."""
    ann = make_user('ann')
    client = sign_in(ann)
    secret = start_set_up(client)
    let_in, results = threading.Event(), {}
    real = set_up.confirm  # the request has read the session by then

    def once_let_in(*args):
        let_in.set()
        return real(*args)

    mocker.patch.object(set_up, 'confirm', side_effect=once_let_in)
    with transaction.atomic():
        users = get_user_model().objects.filter(pk=ann.pk)
        lock_own_rows(users).first()
        users.update(password=make_password(NEW))
        thread = started(lambda: refused(confirm(client, secret)), results, 'answer')
        assert let_in.wait(30)
        if lock_waiters() is not None:  # where the database shows lock waits, prove that it waits
            assert wait_until(lambda: lock_waiters() >= 1, step=0.25)
    thread.join(60)

    assert results['answer'] == (409, 'second_step_changed')
    assert not SecondStep.objects.exists() and not BackupCode.objects.exists()
