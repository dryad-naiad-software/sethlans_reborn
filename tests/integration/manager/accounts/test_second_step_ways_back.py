# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The ways back in for somebody who lost their phone, and what an admin's other actions do to the second step."""
import logging
import os
import subprocess
import sys
from io import StringIO
from pathlib import Path

import pytest
from django.contrib.auth.hashers import make_password
from django.core.management import CommandError, call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext

from sethlans_manager import manage_dispatch
from sethlans_manager.first_start import admin_from_hash
from sethlans_manager.first_start.common import FirstStartError
from tests.integration.manager.sqlite_file_db import file_backed_sqlite
from workers.models import Account, BackupCode, KnownComputer, SecondStep
from workers.services import login_limits
from workers.services.second_step.session_mark import SESSION_MARK_KEY

from .helpers import PASSWORD, make_user, make_worker_user, sign_in
from .second_step_helpers import remember_computer, sign_in_with_code, turn_on

pytestmark = pytest.mark.django_db
NEW_PASSWORD = 'another-long-passphrase-7'
RUN_MANAGER = Path(manage_dispatch.__file__).resolve().parents[1] / 'run_manager.py'


@pytest.fixture
def boss():
    return make_user('boss', staff=True)


@pytest.fixture
def admin(boss):
    return sign_in(boss)


@pytest.fixture
def ann():
    """A person with the second step on and one remembered computer."""
    user = make_user('ann')
    turn_on(user)
    remember_computer(user)
    return user


def kept(user):
    """(is it on, unused paper codes, remembered computers) of the user."""
    return (SecondStep.objects.filter(user=user).exists(),
            BackupCode.objects.filter(user=user, used_at__isnull=True).count(),
            KnownComputer.objects.filter(user=user).count())


def mark_of(user):
    return Account.objects.get(user=user).session_mark


def block_phone_codes(user):
    for _ in range(login_limits.MAX_PHONE_CODES_PER_DAY):
        login_limits.by_phone_code.check_and_record(user.pk)
        login_limits.by_phone_code_day.check_and_record(user.pk)


def phone_codes_blocked(user):
    return (login_limits.by_phone_code.is_rate_limited(user.pk),
            login_limits.by_phone_code_day.is_rate_limited(user.pk))


def run_command(username):
    out = StringIO()
    call_command('second_step_off', username, stdout=out)
    return out.getvalue()


def test_an_admin_turns_it_off_and_the_person_signs_in_with_the_password(admin, ann, django_capture_on_commit_callbacks):
    """Everything of the second step goes, the mark that ends the sessions changes, the password stays."""
    before = mark_of(ann)
    block_phone_codes(ann)

    with django_capture_on_commit_callbacks(execute=True):
        answer = admin.post(f'/api/users/{ann.pk}/second-step-off/')

    assert answer.status_code == 200, answer.content
    assert (answer.json()['username'], answer.json()['second_step']) == ('ann', False)
    assert kept(ann) == (False, 0, 0)
    assert mark_of(ann) not in ('', before)
    assert phone_codes_blocked(ann) == (False, False)
    ann.refresh_from_db()
    assert ann.check_password(PASSWORD)
    sign_in(ann)


def test_an_admin_turning_it_off_ends_every_session_of_the_person(admin, ann):
    """Whoever holds the lost phone is out at the next request, on a remembered computer too; the admin stays."""
    sessions = [sign_in_with_code(ann), sign_in_with_code(ann, remember=True)]
    assert [session.get('/api/auth/user/').status_code for session in sessions] == [200, 200]

    assert admin.post(f'/api/users/{ann.pk}/second-step-off/').status_code == 200

    assert [session.get('/api/auth/user/').status_code for session in sessions] == [401, 401]
    assert [session.get('/api/projects/').status_code for session in sessions] == [401, 401]
    assert admin.get('/api/auth/user/').status_code == 200


def test_turning_off_what_is_off_ends_no_session(admin):
    """200 with the row, and the mark of the sessions stays."""
    ben = make_user('ben')
    session = sign_in(ben)
    answer = admin.post(f'/api/users/{ben.pk}/second-step-off/')
    assert (answer.status_code, answer.json()['second_step']) == (200, False)
    assert mark_of(ben) == ''
    assert session.get('/api/auth/user/').status_code == 200


def test_an_admin_cannot_turn_their_own_off(admin, boss):
    """A stolen admin session must not remove the second step of its own account: that takes the password and a code."""
    turn_on(boss)
    session = admin.session  # it stays signed in, as the one that turned it on does
    session[SESSION_MARK_KEY] = mark_of(boss)
    session.save()
    answer = admin.post(f'/api/users/{boss.pk}/second-step-off/')
    assert (answer.status_code, answer.json()['code']) == (409, 'cannot_change_self')
    assert kept(boss) == (True, 10, 0)


def test_a_worker_or_a_missing_account_is_404(admin):
    """The action reaches persons only."""
    for pk in (999_999, make_worker_user().pk):
        answer = admin.post(f'/api/users/{pk}/second-step-off/')
        assert (answer.status_code, answer.json()['code']) == (404, 'not_found')


def test_a_password_reset_keeps_it_on_but_forgets_computers_and_wrong_codes(
        admin, ann, django_capture_on_commit_callbacks):
    """The new password has to help at once, and no computer signs in without a code any more; other people keep theirs."""
    ben = make_user('ben')
    turn_on(ben)
    remember_computer(ben, 'b' * 64)
    for user in (ann, ben):
        block_phone_codes(user)

    with django_capture_on_commit_callbacks(execute=True):
        answer = admin.post(f'/api/users/{ann.pk}/reset-password/', {'password': NEW_PASSWORD}, format='json')

    assert (answer.status_code, answer.json()['second_step']) == (200, True)
    assert (kept(ann), kept(ben)) == ((True, 10, 0), (True, 10, 1))
    assert (phone_codes_blocked(ann), phone_codes_blocked(ben)) == ((False, False), (True, True))


def test_switching_an_account_off_forgets_its_computers(admin, ann):
    """The computers do not come back with the account; other changes leave them."""
    admin.patch(f'/api/users/{ann.pk}/', {'email': 'a@example.org'}, format='json')
    assert kept(ann) == (True, 10, 1)
    assert admin.patch(f'/api/users/{ann.pk}/', {'is_active': False}, format='json').status_code == 200
    assert kept(ann) == (True, 10, 0)


def test_the_list_says_who_uses_it_with_the_same_queries_for_any_number(admin, ann):
    """True and false per account; no query per account, and the stored secret is not read."""
    def listed():
        with CaptureQueriesContext(connection) as queries:
            rows = admin.get('/api/users/').json()
        return {row['username']: row['second_step'] for row in rows}, queries

    two, few = listed()
    for name in ('ben', 'cy', 'dan', 'eve'):
        turn_on(make_user(name))
    six, many = listed()

    assert two == {'ann': True, 'boss': False}
    assert six == {**two, 'ben': True, 'cy': True, 'dan': True, 'eve': True}
    assert len(many) == len(few)
    assert not any('"secret"' in query['sql'] or '`secret`' in query['sql'] for query in many.captured_queries)


def test_the_command_turns_it_off_once(ann):
    """The first run ends the sessions; a second one says that there was nothing to do and ends none."""
    before = mark_of(ann)
    assert run_command('ann') == "The phone code is off now. The account signs in with its password alone.\n"
    after = mark_of(ann)
    assert kept(ann) == (False, 0, 0) and after not in ('', before)
    assert run_command('ann') == "The phone code was off already. Nothing was changed.\n"
    assert mark_of(ann) == after


def test_the_command_refuses_an_unknown_name_and_a_render_machine(ann):
    """One line and exit 1, never silence; nothing changes."""
    make_worker_user('worker_box')
    for name, text in (('nobody', 'no account named'), ('worker_box', 'belongs to a render machine')):
        with pytest.raises(CommandError, match=text) as refused:
            run_command(name)
        assert refused.value.returncode == 1
    assert kept(ann) == (True, 10, 1)


@pytest.mark.django_db(transaction=True)
def test_the_command_runs_beside_a_running_manager(ann, tmp_path):
    """``run_manager --manage second_step_off`` in a process of its own, while another one has the database open.

    Takes some seconds: a real manager process loads Django. Only on SQLite, where one file is shared.
    """
    with file_backed_sqlite(tmp_path) as path:
        if path is None:
            pytest.skip("only SQLite shares one file between the processes")
        env = {**os.environ, 'SETHLANS_DB_ENGINE': 'sqlite', 'SETHLANS_DB_NAME': path,
               'SETHLANS_MANAGER_DATA_DIR': str(tmp_path / 'data'), 'SETHLANS_MEDIA_ROOT': str(tmp_path / 'media'),
               'SETHLANS_SECURITY_DEBUG': 'True'}
        with connection.cursor() as reading:
            reading.execute('SELECT id FROM workers_secondstep')  # not fetched: the read stays open
            done = subprocess.run([sys.executable, str(RUN_MANAGER), '--manage', 'second_step_off', 'ann'],
                                  env=env, capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, done.stderr
        assert 'The phone code is off now.' in done.stdout
        assert kept(ann) == (False, 0, 0)


@pytest.mark.django_db(transaction=True)
def test_the_command_works_without_a_console(ann, mocker, monkeypatch):
    """The installed Windows program has no output streams; the command still ends with 0, not with an error.

    Without a test transaction: a Django command closes every connection when it ends.
    """
    mocker.patch.object(manage_dispatch, 'setup_django_for_management')
    with monkeypatch.context() as patch:
        patch.setattr(sys, 'stdout', None)
        patch.setattr(sys, 'stderr', None)
        try:
            with pytest.raises(SystemExit) as stop:
                manage_dispatch.dispatch_manage_mode(['run_manager.py', '--manage', 'second_step_off', 'ann'])
        finally:
            for stream in (sys.stdout, sys.stderr):
                if stream is not None:
                    stream.close()
    assert stop.value.code == 0
    assert kept(ann) == (False, 0, 0)


def setup_admin(username, replace):
    return {'username': username, 'email': '', 'password_hash': make_password(NEW_PASSWORD), 'replace_password': replace}


def test_reset_setup_with_replace_its_password_also_turns_it_off(caplog):
    """The only admin without phone and paper codes gets in again; the log says what was done."""
    chief = make_user('chief', staff=True)
    turn_on(chief)
    before = mark_of(chief)

    with caplog.at_level(logging.INFO, logger=admin_from_hash.__name__):
        outcome = admin_from_hash.create_first_admin(setup_admin('chief', True))

    assert outcome == admin_from_hash.REPLACED_SECOND_STEP_OFF
    assert kept(chief) == (False, 0, 0) and mark_of(chief) not in ('', before)
    assert "'chief' and turned its phone code off" in caplog.text
    chief.refresh_from_db()
    sign_in(chief, NEW_PASSWORD)


def test_reset_setup_without_replace_leaves_it_on():
    """Without the tick nothing of the account changes."""
    chief = make_user('chief', staff=True)
    turn_on(chief)
    before = mark_of(chief)
    with pytest.raises(FirstStartError):
        admin_from_hash.create_first_admin(setup_admin('chief', False))
    assert kept(chief) == (True, 10, 0) and mark_of(chief) == before
