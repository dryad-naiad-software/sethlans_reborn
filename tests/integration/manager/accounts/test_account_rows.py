# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-AC-1 and UR-AC-4: the Account row, its key, and who gets one."""
import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction

from sethlans_manager.first_start.accounts import ensure_person_accounts
from workers.models import Account
from workers.services import accounts as account_service

from .helpers import make_user, make_worker_user, needs_case_distinct_usernames

pytestmark = pytest.mark.django_db
User = get_user_model()


def test_a_missing_row_is_made_while_the_user_row_is_locked(mocker):
    """UR-AC-1: createsuperuser makes no row; ensure_account makes it under the user row's lock."""
    user = make_user('boss', staff=True, account=False)
    lock = mocker.spy(account_service, 'lock_own_rows')

    account = account_service.ensure_account(user)

    assert (account.user_id, account.username_key, account.approval) == (user.pk, 'boss', 'approved')
    assert account.must_change_password is False and account.may_send_unreal is False
    assert lock.call_count == 1 and lock.call_args.args[0].model is User
    assert account_service.ensure_account(user).pk == account.pk
    assert lock.call_count == 1  # an existing row costs no lock


def test_worker_service_users_never_get_a_row():
    """UR-AC-1: worker agents are Django users with no Account."""
    worker = make_worker_user()
    assert account_service.ensure_account(worker) is None
    assert not Account.objects.filter(user=worker).exists()


def test_the_key_decides_uniqueness():
    """UR-AC-4: two accounts cannot share a key; Ann and ann cannot both be made by a sign-up."""
    make_user('Ann')
    with pytest.raises(IntegrityError), transaction.atomic():
        Account.objects.create(user=User.objects.create_user('other'), username_key='ann')


@needs_case_distinct_usernames
def test_two_old_names_that_differ_by_case_still_get_rows():
    """UR-AC-4: older users 'Ann' and 'ann' (case-sensitive in Django) each get a row; the later key is made unique."""
    first = make_user('Ann', account=False)
    second = make_user('ann', account=False)

    assert account_service.ensure_account(first).username_key == 'ann'
    key = account_service.ensure_account(second).username_key

    assert key == f'ann~{second.pk}'


def test_the_first_start_step_makes_the_missing_rows_once():
    """UR-AC-1: the first start gives every person a row, workers none, and a second run changes nothing."""
    admin = make_user('boss', staff=True, account=False)
    user = make_user('ann', account=False)
    worker = make_worker_user()

    assert ensure_person_accounts() == 2
    assert ensure_person_accounts() == 0

    assert set(Account.objects.values_list('user_id', flat=True)) == {admin.pk, user.pk}
    assert not Account.objects.filter(user=worker).exists()


def _unusable(username):
    user = make_user(username, account=False)
    user.set_unusable_password()
    user.save()
    return user


@pytest.mark.parametrize('make', [
    pytest.param(lambda: _unusable('ghost'), id='unusable-password'),
    pytest.param(lambda: make_user('Worker_Lookalike', account=False), id='worker-prefix-non-staff'),
])
def test_users_that_are_not_persons_get_no_row(make):
    """UR-AC-1: no usable password, or a non-staff user named worker_... (any case), gives no Account;
    the first start skips them."""
    user = make()
    person = make_user('ann', account=False)

    assert account_service.ensure_account(user) is None
    assert ensure_person_accounts() == 1

    assert set(Account.objects.values_list('user_id', flat=True)) == {person.pk}


def test_a_lost_race_on_the_key_is_looked_up_by_user_then_retried_with_the_pk_key(mocker):
    """UR-AC-4: two users whose keys clash, signing in at once: the loser is made with the pk key.

    The clash is made by ``_free_key`` (both read "the key is free" before either row exists),
    so the names differ by more than case and the test runs on every database.
    """
    first = make_user('Ann', account=False)
    second = make_user('Anna', account=False)
    mocker.patch.object(account_service, '_free_key', side_effect=lambda user: 'ann')
    assert account_service.ensure_account(first).username_key == 'ann'

    account = account_service.ensure_account(second)

    assert account.username_key == f'anna~{second.pk}'
    assert Account.objects.filter(user=second).count() == 1


def test_a_staff_user_named_worker_x_with_a_password_is_a_person():
    """UR-AC-1: only a non-staff user in the worker prefix is a leftover service user; an admin keeps an Account."""
    admin = make_user('worker_x', staff=True, account=False)
    assert account_service.ensure_account(admin).username_key == 'worker_x'
