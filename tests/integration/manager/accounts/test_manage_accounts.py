# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-MG-1 to UR-MG-3: list, create, change, approve, reject, reset."""
import pytest
from django.contrib.auth import get_user_model

from workers.models import Account, AccountApproval, ClientPairingCode, ClientToken
from workers.services import client_pairing

from .helpers import (
    LOGIN_URL, PASSWORD, USER_URL, browser, client_token_client, make_project, make_user, make_worker_user, sign_in,
)

pytestmark = pytest.mark.django_db
User = get_user_model()
NEW_PASSWORD = 'another-long-passphrase-7'


@pytest.fixture
def boss():
    return make_user('boss', staff=True)


@pytest.fixture
def admin(boss):
    return sign_in(boss)


def row_of(admin, username):
    return next(row for row in admin.get('/api/users/').json() if row['username'] == username)


def test_list_has_every_person_and_no_worker(admin, boss, scene_roots, default_version):
    """UR-MG-1: id, role, state, tick, dates, project count and scene bytes; workers are not in it."""
    from tests.integration.manager.scene_helpers import scene_asset
    ann = make_user('ann')
    make_user('waiting', active=False, approval=AccountApproval.PENDING)
    make_user('off', active=False)
    make_worker_user()
    Account.objects.filter(user=ann).update(may_send_unreal=True)
    for name in ('One', 'Two'):
        scene_asset(make_project(ann, f'Ann {name}'), 'Scene')
    rows = {row['username']: row for row in admin.get('/api/users/').json()}
    assert sorted(rows) == ['ann', 'boss', 'off', 'waiting']
    assert [rows[n]['role'] for n in ('boss', 'ann')] == ['admin', 'user']
    assert [rows[n]['state'] for n in ('ann', 'waiting', 'off')] == ['active', 'pending', 'deactivated']
    assert (rows['ann']['may_send_unreal'], rows['ann']['project_count'], rows['boss']['project_count']) == (True, 2, 0)
    assert rows['ann']['scene_bytes'] > 0 and rows['off']['scene_bytes'] == 0
    assert set(rows['ann']) == {'id', 'username', 'email', 'role', 'state', 'may_send_unreal', 'second_step',
                                'created_at', 'last_login', 'project_count', 'scene_bytes'}


def test_create_makes_an_approved_account_that_must_change_its_password(admin, boss):
    """UR-MG-2: 201 with the row; the first sign in says must_change_password; an admin gets both flags."""
    made = admin.post('/api/users/', {'username': 'newbie', 'password': PASSWORD, 'email': 'n@example.org',
                                      'may_send_unreal': True}, format='json')
    assert made.status_code == 201, made.content
    assert (made.json()['role'], made.json()['state'], made.json()['may_send_unreal']) == ('user', 'active', True)
    answer = browser().post(LOGIN_URL, {'username': 'newbie', 'password': PASSWORD}, format='json')
    assert answer.json()['must_change_password'] is True
    admin.post('/api/users/', {'username': 'second', 'password': PASSWORD, 'is_admin': True}, format='json')
    second = User.objects.get(username='second')
    assert (second.is_staff, second.is_superuser) == (True, True)
    assert Account.objects.get(user=second).approved_by == boss


@pytest.mark.parametrize('body', [
    pytest.param({'username': 'BOSS', 'password': PASSWORD}, id='taken-other-case'),
    pytest.param({'username': 'worker_x', 'password': PASSWORD}, id='reserved'),
    pytest.param({'username': 'okname', 'password': 'short'}, id='weak'),
    pytest.param({'username': 'okname', 'password': PASSWORD, 'is_admin': 'yes'}, id='not-a-bool'),
    pytest.param({'username': 'okname', 'password': PASSWORD, 'extra': 1}, id='unknown-key'),
])
def test_create_refuses_bad_bodies(admin, body):
    """UR-MG-2, UR-AC-4, UR-AC-5: 400, and no user is made."""
    before = User.objects.count()
    assert admin.post('/api/users/', body, format='json').status_code == 400
    assert User.objects.count() == before


CHANGES = [
    pytest.param({'email': 'a@example.org'}, lambda u, a: u.email == 'a@example.org', id='email'),
    pytest.param({'may_send_unreal': True}, lambda u, a: a.may_send_unreal, id='unreal-tick'),
    pytest.param({'is_admin': True}, lambda u, a: (u.is_staff, u.is_superuser) == (True, True), id='promote'),
    pytest.param({'is_active': False}, lambda u, a: not u.is_active, id='deactivate'),
]


@pytest.mark.parametrize('body, check', CHANGES)
def test_change_one_account(admin, body, check):
    """UR-MG-3: each field changes and the answer carries the row."""
    ann = make_user('ann')
    response = admin.patch(f'/api/users/{ann.pk}/', body, format='json')
    assert response.status_code == 200, response.content
    ann.refresh_from_db()
    assert check(ann, ann.account)


def test_demote_clears_both_flags_and_keeps_the_projects(admin):
    """UR-AC-3, UR-MG-4: a demoted admin keeps their projects."""
    other = make_user('other', staff=True)
    project = make_project(other, 'OtherWork')
    assert admin.patch(f'/api/users/{other.pk}/', {'is_admin': False}, format='json').status_code == 200
    other.refresh_from_db()
    assert (other.is_staff, other.is_superuser) == (False, False)
    project.refresh_from_db()
    assert project.owner == other


@pytest.mark.parametrize('body', [{'is_admin': 'yes'}, {'email': 'nope'}, {'role': 'admin'}])
def test_change_refuses_bad_bodies(admin, body):
    """UR-MG-3: wrong types, a bad email and unknown keys are 400."""
    ann = make_user('ann')
    assert admin.patch(f'/api/users/{ann.pk}/', body, format='json').status_code == 400


def test_deactivating_deletes_unused_pairing_codes_and_blocks_sign_in(admin):
    """UR-MG-3: deactivate deletes the unused codes (the computers stay); the account cannot sign in."""
    ann = make_user('ann')
    client_pairing.create_code(ann, 'blender')
    client_token_client(ann, 'blender')
    client_pairing.create_code(ann, 'unreal')
    admin.patch(f'/api/users/{ann.pk}/', {'is_active': False}, format='json')
    assert ClientPairingCode.objects.filter(user=ann, used_at__isnull=True).count() == 0
    assert ClientToken.objects.filter(user=ann).count() == 1
    assert browser().post(LOGIN_URL, {'username': 'ann', 'password': PASSWORD}, format='json').status_code == 401


def test_a_redeem_that_waits_for_the_lock_sees_the_deactivation(mocker):
    """UR-MG-3: redeem_code reads is_active again after its user lock."""
    ann = make_user('ann')
    code, _ = client_pairing.create_code(ann, 'blender')
    real = client_pairing._lock_user

    def deactivated_meanwhile(user_id):
        User.objects.filter(pk=user_id).update(is_active=False)
        real(user_id)

    mocker.patch.object(client_pairing, '_lock_user', deactivated_meanwhile)
    with pytest.raises(client_pairing.InvalidCode):
        client_pairing.redeem_code(code=client_pairing.normalize_code(code), client_kind='blender',
                                   computer_name='PC', client_version='1.0.0', host_version='4.2.3')
    assert ClientToken.objects.count() == 0


def test_a_pending_account_is_409_for_a_change(admin):
    """UR-MG-3: PATCH on a pending account is 409; the refusal names the buttons of the Users page (#883)."""
    waiting = make_user('waiting', active=False, approval=AccountApproval.PENDING)
    answer = admin.patch(f'/api/users/{waiting.pk}/', {'email': 'a@example.org'}, format='json')
    assert answer.status_code == 409
    assert answer.json()['detail'] == "This account is waiting for approval. Accept or refuse it first."


def test_approve_lets_a_pending_account_in_once(admin, boss):
    """UR-MG-3: approve makes the user active and records who and when; a second approve changes nothing."""
    waiting = make_user('waiting', active=False, approval=AccountApproval.PENDING)
    assert admin.post(f'/api/users/{waiting.pk}/approve/').json()['state'] == 'active'
    account = Account.objects.get(user=waiting)
    assert (account.approval, account.approved_by, account.user.is_active) == (AccountApproval.APPROVED, boss, True)
    stamp = account.approved_at
    assert admin.post(f'/api/users/{waiting.pk}/approve/').status_code == 200
    account.refresh_from_db()
    assert account.approved_at == stamp


def test_reject_deletes_only_a_pending_account(admin):
    """UR-MG-3: reject deletes a pending account (204); an approved one is 409 and stays."""
    waiting = make_user('waiting', active=False, approval=AccountApproval.PENDING)
    ann = make_user('ann')
    assert admin.post(f'/api/users/{waiting.pk}/reject/').status_code == 204
    assert admin.post(f'/api/users/{ann.pk}/reject/').status_code == 409
    assert [User.objects.filter(pk=u.pk).exists() for u in (waiting, ann)] == [False, True]


def test_reset_password_forces_a_change_and_disconnects_everything(admin):
    """UR-MG-3: the new password works and must be changed; sessions, tokens and codes are gone."""
    ann = make_user('ann')
    session = sign_in(ann)
    client_token_client(ann, 'blender')
    client_pairing.create_code(ann, 'unreal')
    response = admin.post(f'/api/users/{ann.pk}/reset-password/', {'password': NEW_PASSWORD}, format='json')
    assert response.status_code == 200, response.content
    assert session.get(USER_URL).status_code in (401, 403)
    assert (ClientToken.objects.filter(user=ann).count(), ClientPairingCode.objects.filter(user=ann).count()) == (0, 0)
    assert browser().post(LOGIN_URL, {'username': 'ann', 'password': PASSWORD}, format='json').status_code == 401
    answer = browser().post(LOGIN_URL, {'username': 'ann', 'password': NEW_PASSWORD}, format='json')
    assert answer.json()['must_change_password'] is True


def test_reset_password_is_refused_for_oneself(admin, boss):
    """One's own password is changed through auth/password/, with the current one; nothing changes here."""
    response = admin.post(f'/api/users/{boss.pk}/reset-password/', {'password': NEW_PASSWORD}, format='json')
    assert (response.status_code, response.json()['code']) == (409, 'cannot_change_self')
    boss.refresh_from_db()
    assert boss.check_password(PASSWORD)
    assert admin.get(USER_URL).json()['must_change_password'] is False


@pytest.mark.parametrize('body', [{'password': 'short'}, {'password': 'ann'}, {'password': 5}, {'password': 'x', 'a': 1}])
def test_reset_password_refuses_bad_passwords_and_changes_nothing(admin, body):
    """UR-MG-3, UR-AC-5: 400, and the old password still works."""
    ann = make_user('ann')
    assert admin.post(f'/api/users/{ann.pk}/reset-password/', body, format='json').status_code == 400
    assert browser().post(LOGIN_URL, {'username': 'ann', 'password': PASSWORD}, format='json').status_code == 200
