# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-MG-4 (the lock step and its rules), UR-MG-5 (delete), UR-MG-6 (settings)."""
import threading
import time

import pytest
from django.contrib.auth import get_user_model
from django.db import DatabaseError, connection, transaction

from workers.models import ClientToken, Job, ManagerSettings, Project, Worker
from workers.refusals import Refusal
from workers.services import account_admin
from workers.services.account_locks import lock_accounts
from workers.services.account_projects import candidate_names

from .helpers import client_token_client, make_project, make_user, make_worker_user, needs_row_locks, sign_in

pytestmark = pytest.mark.django_db
User = get_user_model()


@pytest.fixture
def boss():
    return make_user('boss', staff=True)


@pytest.fixture
def admin(boss):
    return sign_in(boss)


def code_of(response):
    return response.status_code, response.json().get('code')


@pytest.mark.parametrize('call', [
    pytest.param(lambda c, pk: c.patch(f'/api/users/{pk}/', {'is_admin': False}, format='json'), id='demote'),
    pytest.param(lambda c, pk: c.patch(f'/api/users/{pk}/', {'is_active': False}, format='json'), id='deactivate'),
    pytest.param(lambda c, pk: c.delete(f'/api/users/{pk}/'), id='delete'),
])
@pytest.mark.parametrize('with_another_admin, code', [(False, 'last_admin'), (True, 'cannot_change_self')])
def test_an_admin_cannot_demote_deactivate_or_delete_themselves(admin, boss, call, with_another_admin, code):
    """UR-MG-4: 409 for the last admin, and for oneself even with other admins; nothing changes."""
    if with_another_admin:
        make_user('other', staff=True)
    assert code_of(call(admin, boss.pk)) == (409, code)
    boss.refresh_from_db()
    assert (boss.is_staff, boss.is_active) == (True, True)


def test_the_target_is_gone_or_a_workers_service_user_is_404(admin):
    """UR-MG-4: a missing id and a worker's service user answer 404; no write path reaches a worker."""
    worker = make_worker_user('worker_box')
    for pk in (999_999, worker.pk):
        assert code_of(admin.delete(f'/api/users/{pk}/')) == (404, 'not_found')
        assert admin.patch(f'/api/users/{pk}/', {'email': 'a@example.org'}, format='json').status_code == 404
        assert admin.post(f'/api/users/{pk}/reset-password/', {'password': 'x'}, format='json').status_code == 404
    assert Worker.objects.filter(user=worker).exists()


def test_an_acting_admin_demoted_meanwhile_is_403_and_nothing_moves():
    """UR-MG-4: the service decides from the locked rows; a stale acting user cannot delete."""
    acting, other, ann = make_user('acting', staff=True), make_user('other', staff=True), make_user('ann')
    project = make_project(ann, 'AnnWork')
    stale = User.objects.get(pk=acting.pk)
    User.objects.filter(pk=acting.pk).update(is_staff=False, is_superuser=False)
    with pytest.raises(Refusal) as refusal:
        account_admin.delete_user(stale, ann.pk)
    assert (refusal.value.status_code, refusal.value.detail['code']) == (403, 'not_admin')
    project.refresh_from_db()
    assert project.owner == ann and User.objects.filter(pk=ann.pk).exists() and other.is_staff


def lock_waiters():
    """How many sessions wait for a row lock now; ``None`` where the database cannot tell."""
    # MySQL: performance_schema.data_lock_waits is not cached. MariaDB has none, and its INNODB_TRX is a cache
    # that refreshes only after 100 ms without reads (see the ``step`` of wait_until).
    mysql = ("SELECT count(*) FROM performance_schema.data_lock_waits" if not getattr(connection, 'mysql_is_mariadb', False)
             else "SELECT count(*) FROM information_schema.INNODB_TRX WHERE trx_state = 'LOCK WAIT'")
    # PostgreSQL: pg_stat_activity stays as first read until the transaction ends; pg_locks is read live.
    query = {'postgresql': "SELECT count(*) FROM pg_locks WHERE NOT granted",
             'mysql': mysql}.get(connection.vendor)
    if query is None:
        return None
    try:
        with connection.cursor() as cursor:
            cursor.execute(query)
            return cursor.fetchone()[0]
    except DatabaseError:
        return None


def wait_until(condition, seconds=10, step=0.02):
    """Poll every ``step`` seconds to a deadline (no fixed sleep)."""
    deadline = time.monotonic() + seconds
    pause = threading.Event()
    while not condition():
        if time.monotonic() > deadline:
            return False
        pause.wait(step)
    return True


def in_thread(call, outcome, key):
    """A thread running ``call``; its result or Refusal goes to ``outcome[key]``; its connection is closed."""
    def run():
        try:
            outcome[key] = call()
        except Refusal as refusal:
            outcome[key] = (refusal.status_code, str(refusal.detail['code']))  # plain str, not ErrorDetail
        finally:
            connection.close()
    thread = threading.Thread(target=run)
    return thread


@needs_row_locks
@pytest.mark.django_db(transaction=True)
def test_a_delete_waits_for_a_demotion_and_then_is_403():
    """UR-MG-4, test 7: three admins; one is demoted while they delete an account; 403 and nothing moved."""
    a, b, c = (make_user(name, staff=True) for name in ('adm_a', 'adm_b', 'adm_c'))
    ann = make_user('ann')
    project = make_project(ann, 'AnnWork')
    locked, release, outcome = threading.Event(), threading.Event(), {}

    def demote():
        try:
            with transaction.atomic():
                lock_accounts(a, b.pk)
                User.objects.filter(pk=b.pk).update(is_staff=False, is_superuser=False)
                locked.set()
                release.wait(20)
        finally:
            connection.close()

    first = threading.Thread(target=demote)
    second = in_thread(lambda: account_admin.delete_user(User.objects.get(pk=b.pk), ann.pk), outcome, 'delete')
    try:
        first.start()
        assert locked.wait(10)
        second.start()
        if lock_waiters() is not None:  # where the database shows lock waits, prove the delete waits on them
            # step 0.25: the InnoDB information_schema cache refreshes only after 100 ms without reads
            assert wait_until(lambda: lock_waiters() >= 1, step=0.25), "the delete never waited for the demotion's locks"
    finally:
        release.set()
        first.join(20)
        second.join(20)
    assert outcome == {'delete': (403, 'not_admin')}
    project.refresh_from_db()
    c.refresh_from_db()
    assert project.owner == ann and User.objects.filter(pk=ann.pk).exists() and c.is_staff


@needs_row_locks
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('act', [
    pytest.param(lambda me, other: account_admin.change_user(me, other.pk, {'is_admin': False}), id='demote'),
    pytest.param(lambda me, other: account_admin.delete_user(me, other.pk), id='delete'),
])
def test_two_admins_acting_on_each_other_at_once_leave_exactly_one(act):
    """UR-MG-4: whoever locks first wins; the other sees itself gone or demoted: 403 not_admin; one admin stays."""
    a, b = make_user('adm_a', staff=True), make_user('adm_b', staff=True)
    start, outcome = threading.Barrier(2), {}

    def side(me, other):
        def call():
            start.wait(10)
            act(User.objects.get(pk=me.pk), other)
            return 'done'
        return call

    threads = [in_thread(side(a, b), outcome, 'a'), in_thread(side(b, a), outcome, 'b')]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    assert sorted(map(str, outcome.values())) == sorted(['done', str((403, 'not_admin'))])
    assert User.objects.filter(is_staff=True, is_active=True).count() == 1


def test_delete_moves_projects_in_pk_order_and_renames_a_clash(admin, boss):
    """UR-MG-5: the projects go to the deleting admin; a taken name gets ' (<username>)', cut inside 40."""
    ann = make_user('ann')
    long_name = 'L' * 40
    make_project(boss, 'Shared name')
    make_project(boss, long_name)
    make_project(boss, 'Shared name (ann)')
    for name in ('Shared name', long_name, 'Free name', 'Shared name (ann)'):
        make_project(ann, name)
    response = admin.delete(f'/api/users/{ann.pk}/')
    assert (response.status_code, response.json()) == (200, {'moved_projects': 4})
    names = list(Project.objects.filter(owner=boss).order_by('name').values_list('name', flat=True))
    assert len(names) == 7 and len(set(names)) == 7 and all(len(n) <= 40 for n in names)
    assert 'Free name' in names and 'L' * 34 + ' (ann)' in names and 'Shared name (ann) (ann)' in names
    assert not User.objects.filter(pk=ann.pk).exists()


def test_a_long_first_admin_name_cannot_overflow_a_project_name(admin, boss):
    """UR-MG-5: a 150-character username is cut inside the tag; every candidate fits in 40 and keeps the name's start."""
    names = list(candidate_names('N' * 40, 'u' * 150))
    assert max(map(len, names)) == 40 and all(n.startswith('N') for n in names)
    old = make_user('o' * 150, staff=True)
    make_project(boss, 'Clash name')
    make_project(old, 'Clash name')
    assert admin.delete(f'/api/users/{old.pk}/').json() == {'moved_projects': 1}
    moved = Project.objects.filter(owner=boss).exclude(name='Clash name').get()
    assert len(moved.name) <= 40 and moved.name.startswith('C') and '(ooo' in moved.name


def test_candidate_names_stay_inside_forty_characters():
    """UR-MG-5: the name as it is, then the tag, then the tag and a number."""
    names = list(candidate_names('N' * 40, 'ann'))
    assert names[:3] == ['N' * 40, 'N' * 34 + ' (ann)', 'N' * 32 + ' (ann) 2']
    assert max(map(len, names)) == 40


def test_delete_keeps_workers_removes_tokens_and_leaves_running_jobs(admin, boss, scene_roots, default_version):
    """UR-MG-5: an accepted worker stays accepted with its mark cleared; client tokens go; a running job is untouched."""
    from tests.integration.manager.scene_helpers import scene_asset
    ann = make_user('ann')
    worker_user = make_worker_user('worker_box')
    Worker.objects.filter(user=worker_user).update(approval='accepted', accepted_by=ann, disabled_by=ann)
    client_token_client(ann, 'blender')
    asset = scene_asset(make_project(ann, 'AnnWork'), 'Scene')
    job = Job.objects.create(name='Running', asset=asset, output_file_pattern='//o/f_####.png', start_frame=1,
                             end_frame=1, status='RENDERING', assigned_worker=Worker.objects.get(user=worker_user))
    assert admin.delete(f'/api/users/{ann.pk}/').status_code == 200
    worker = Worker.objects.get(user=worker_user)
    assert (worker.approval, worker.accepted_by, worker.disabled_by) == ('accepted', None, None)
    assert ClientToken.objects.count() == 0
    job.refresh_from_db()
    assert (job.status, job.assigned_worker_id) == ('RENDERING', worker.pk)
    assert Project.objects.get(name='AnnWork').owner == boss


def test_account_settings_defaults_and_a_full_put(admin):
    """UR-MG-6: the defaults; PUT stores all three; null is no limit; nothing else on the row changes."""
    assert admin.get('/api/account-settings/').json() == {
        'signup_enabled': False, 'signup_needs_approval': True, 'user_scene_limit_gb': None}
    key = ManagerSettings.objects.get(pk=1).enrollment_key
    body = {'signup_enabled': True, 'signup_needs_approval': False, 'user_scene_limit_gb': 50}
    assert admin.put('/api/account-settings/', body, format='json').json() == body
    assert admin.put('/api/account-settings/', {**body, 'user_scene_limit_gb': None}, format='json').status_code == 200
    row = ManagerSettings.objects.get(pk=1)
    assert (row.signup_enabled, row.signup_needs_approval, row.user_scene_limit_gb) == (True, False, None)
    assert row.enrollment_key == key


@pytest.mark.parametrize('change', [
    {'signup_enabled': 'true'}, {'signup_needs_approval': 1}, {'user_scene_limit_gb': 0}, {'user_scene_limit_gb': '5'},
    {'user_scene_limit_gb': 1.5}, {'extra': 1}, {'signup_enabled': None},
])
def test_account_settings_refuse_bad_bodies(admin, change):
    """UR-MG-6: strict types, a limit of at least 1, no unknown keys; the row is unchanged."""
    body = {'signup_enabled': True, 'signup_needs_approval': True, 'user_scene_limit_gb': 5, **change}
    assert admin.put('/api/account-settings/', body, format='json').status_code == 400
    assert admin.put('/api/account-settings/', {'signup_enabled': True}, format='json').status_code == 400
    assert ManagerSettings.objects.get(pk=1).signup_enabled is False
