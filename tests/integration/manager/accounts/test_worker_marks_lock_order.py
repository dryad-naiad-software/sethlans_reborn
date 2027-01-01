# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#900: turning a machine off (or accepting it) names an admin on the machine's
row; the account delete clears such marks.  Both lock User rows first, then
the Worker row, so neither waits for a row the other holds while it holds one
the other wants.
"""
import threading

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.authtoken.models import Token

from tests.row_lock_sql import captured_sql, locked_tables
from workers.models import Worker
from workers.refusals import Refusal
from workers.services import account_admin, worker_admin

from ..delete_lock_helpers import row_locks
from .helpers import make_user, make_worker_user, needs_row_locks
from .test_lock_and_delete import in_thread, lock_waiters, wait_until

pytestmark = pytest.mark.django_db
User = get_user_model()


@pytest.fixture
def machine():
    user = make_worker_user('worker_box')
    Token.objects.get_or_create(user=user)
    return Worker.objects.get(user=user)


def _accept(pk, admin):
    Worker.objects.filter(pk=pk).update(approval='pending')
    return worker_admin.accept(pk, admin, worker_admin._current_verify_code(Worker.objects.get(pk=pk)))


@pytest.mark.parametrize('act, mark', [(worker_admin.disable, 'disabled_by'), (_accept, 'accepted_by')],
                         ids=['disable', 'accept'])
def test_900_the_admins_row_is_locked_before_the_machine_names_them(machine, act, mark, monkeypatch):
    monkeypatch.setattr('sethlans_manager.runtime_state.manager_id', '0a1b2c3d-0000-4000-8000-000000000000')
    boss = make_user('boss', staff=True)
    with row_locks(), CaptureQueriesContext(connection) as ctx:
        act(machine.pk, boss)
    sqls = captured_sql(ctx)
    user_lock = next(i for i, sql in enumerate(sqls) if 'FOR UPDATE' in sql and 'FROM "auth_user"' in sql)
    named = next(i for i, sql in enumerate(sqls)
                 if sql.startswith('UPDATE "workers_worker"') and f'"{mark}_id" = {boss.pk}' in sql)
    worker_lock = next((i for i, sql in enumerate(sqls) if 'FOR UPDATE' in sql and 'FROM "workers_worker"' in sql), named)
    assert user_lock < min(named, worker_lock)
    assert locked_tables(sqls[user_lock]) == {'auth_user'}
    machine.refresh_from_db()
    assert getattr(machine, mark) == boss


def test_900_an_admin_deleted_meanwhile_turns_nothing_off(machine):
    """The request passed its check, then the account went: 403, not a broken foreign key."""
    boss = make_user('boss', staff=True)
    stale = User.objects.get(pk=boss.pk)
    boss.delete()
    with pytest.raises(Refusal) as refusal:
        worker_admin.disable(machine.pk, stale)
    assert refusal.value.status_code == 403
    machine.refresh_from_db()
    assert machine.disabled_at is None


@needs_row_locks
@pytest.mark.django_db(transaction=True)
def test_900_a_machine_is_turned_off_while_the_user_who_accepted_it_is_deleted(machine, monkeypatch):
    """The delete holds the User rows; the turn-off waits for them, without the machine's row the delete needs next."""
    a, b = make_user('adm_a', staff=True), make_user('adm_b', staff=True)
    Worker.objects.filter(pk=machine.pk).update(accepted_by=b)
    holding, go_on, outcome = threading.Event(), threading.Event(), {}
    clear_marks = account_admin._clear_worker_marks

    def clear_later(user_id):
        holding.set()
        go_on.wait(20)
        clear_marks(user_id)

    monkeypatch.setattr(account_admin, '_clear_worker_marks', clear_later)
    delete = in_thread(lambda: account_admin.delete_user(a, b.pk), outcome, 'delete')
    turn_off = in_thread(lambda: worker_admin.disable(machine.pk, a) is not None, outcome, 'off')
    try:
        delete.start()
        assert holding.wait(10)
        turn_off.start()
        if lock_waiters() is not None:
            assert wait_until(lambda: lock_waiters() >= 1, step=0.25), "turning the machine off never waited"
    finally:
        go_on.set()
        delete.join(20)
        turn_off.join(20)
    assert outcome == {'delete': 0, 'off': True}
    machine.refresh_from_db()
    assert (machine.accepted_by, machine.disabled_by) == (None, a)
