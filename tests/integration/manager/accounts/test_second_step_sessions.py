# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A change of the second step ends the sessions of the account; the one that made the change goes on."""
import pytest
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.db import transaction

from sethlans_manager import upload_auth
from workers import auth_backend
from workers.models import KnownComputer
from workers.refusals import Refusal
from workers.services import login_limits
from workers.services.second_step import own_session, session_mark, state

from .helpers import LOGIN_URL, PASSWORD, PASSWORD_URL, USER_URL, make_user, sign_in
from .second_step_helpers import remember_computer, turn_on

pytestmark = pytest.mark.django_db
NEW = 'a-brand-new-passphrase-42'


@pytest.fixture
def ann():
    return make_user('ann')


def key_of(client):
    return client.cookies['sessionid'].value


def change_password(client):
    return client.post(PASSWORD_URL, {'current_password': PASSWORD, 'new_password': NEW}, format='json')


def turn_on_from(user, session_key):
    """Turn the second step on and keep the session of ``session_key``, as the page will."""
    with transaction.atomic():
        locked = get_user_model().objects.select_for_update().get(pk=user.pk)
        store = own_session.load_or_refuse(session_key, locked)
        turn_on(user)
        store[session_mark.SESSION_MARK_KEY] = session_mark.mark_of(get_user_model().objects.get(pk=user.pk))
        own_session.write(store)


def gate_user(session_key):
    """Whom the check before a large upload takes this session for."""
    return upload_auth._session_user(Session.get_session_store_class()(session_key))


@pytest.mark.parametrize('on_before, change', [
    pytest.param(False, turn_on, id='turned-on'),
    pytest.param(True, lambda user: state.clear(user.pk), id='turned-off'),
])
def test_a_change_ends_the_sessions_without_touching_them(ann, on_before, change):
    """Signed out for pages and large uploads; the session row and the cookie stay as they are."""
    client, ben = sign_in(ann), sign_in(make_user('ben'))
    if on_before:
        turn_on_from(ann, key_of(client))
    key = key_of(client)
    assert gate_user(key) == ann
    stored = Session.objects.get(session_key=key).session_data

    change(ann)
    response = client.get(USER_URL)

    assert response.status_code == 401
    assert 'sessionid' not in response.cookies
    assert gate_user(key) is None
    assert Session.objects.get(session_key=key).session_data == stored
    assert ben.get(USER_URL).status_code == 200


def test_the_session_that_makes_the_change_goes_on_with_its_key_and_end(ann):
    """Turning it on keeps the calling session as it is; the other one of the same account ends."""
    mine, other = sign_in(ann), sign_in(ann)
    end = Session.objects.get(session_key=key_of(mine)).expire_date

    turn_on_from(ann, key_of(mine))

    assert mine.get(USER_URL).status_code == 200
    assert gate_user(key_of(mine)) == ann
    assert other.get(USER_URL).status_code == 401
    assert Session.objects.get(session_key=key_of(mine)).expire_date == end


@pytest.mark.parametrize('ask', [
    pytest.param(lambda client: client.get(USER_URL).status_code == 200, id='request'),
    pytest.param(lambda client: gate_user(key_of(client)) is not None, id='large-upload'),
])
def test_a_request_beside_the_change_goes_on(ann, mocker, ask):
    """The change is saved after the request read its session and before it read the account: still signed in."""
    client = sign_in(ann)
    key = key_of(client)
    real, waiting = auth_backend.SessionModelBackend.get_user, [True]

    def change_first(self, user_id):
        if waiting:
            waiting.clear()
            turn_on_from(ann, key)
        return real(self, user_id)

    mocker.patch.object(auth_backend.SessionModelBackend, 'get_user', change_first)

    assert ask(client)
    assert not waiting
    assert client.get(USER_URL).status_code == 200


def test_a_session_gone_meanwhile_is_not_taken_for_one_without_a_mark(ann, mocker):
    """The second look finds no session: it is over, although an empty one carries no other mark."""
    turn_on(ann)
    client = sign_in(ann)
    user = get_user_model().objects.get(pk=ann.pk)
    user.account.session_mark = ''
    store = Session.get_session_store_class()(key_of(client))
    assert store[session_mark.SESSION_MARK_KEY] != ''
    Session.objects.all().delete()
    assert session_mark.current_session(store, user) is None


def test_every_sign_in_gets_a_new_key_and_an_ended_session_stays_ended(ann):
    """Signing in again in the browser of an ended session starts another one."""
    client = sign_in(ann)
    old_key = key_of(client)
    turn_on(ann)

    response = client.post(LOGIN_URL, {'username': 'ann', 'password': PASSWORD}, format='json')

    assert response.status_code == 200
    assert key_of(client) != old_key
    assert client.get(USER_URL).status_code == 200
    assert gate_user(old_key) is None and not Session.objects.filter(session_key=old_key).exists()


def test_a_normal_request_costs_no_query_more(ann, django_assert_num_queries):
    """The session and the user with the account: two queries, with the second step on or off."""
    client = sign_in(ann)
    with django_assert_num_queries(2):
        assert client.get(USER_URL).status_code == 200
    turn_on_from(ann, key_of(client))
    with django_assert_num_queries(2):
        assert client.get(USER_URL).status_code == 200


def test_writing_a_session_that_was_ended_meanwhile_is_refused(ann):
    """Signed out between the check and the write: 409, so the whole change rolls back."""
    key = key_of(sign_in(ann))
    store = own_session.load_or_refuse(key, ann)
    Session.objects.filter(session_key=key).delete()
    for act in (lambda: own_session.write(store), lambda: own_session.load_or_refuse(key, ann)):
        with pytest.raises(Refusal) as refusal:
            act()
        assert (refusal.value.status_code, refusal.value.detail['code']) == (409, 'second_step_changed')
    assert not Session.objects.filter(session_key=key).exists()


def test_the_own_password_change_gives_the_browser_a_new_session(ann):
    """204 with a new cookie that works at once and keeps the mark; the old key is over."""
    client = sign_in(ann)
    turn_on_from(ann, key_of(client))
    old_key = key_of(client)

    response = change_password(client)

    assert response.status_code == 204
    new_key = response.cookies['sessionid'].value
    assert new_key and new_key != old_key
    assert client.get(USER_URL).status_code == 200
    assert gate_user(new_key) == ann
    assert gate_user(old_key) is None and not Session.objects.filter(session_key=old_key).exists()


def test_the_own_password_change_forgets_computers_and_wrong_phone_codes(ann, django_capture_on_commit_callbacks):
    """Nobody is let in by what was remembered under the old password, and the owner need not wait for a day."""
    ben = make_user('ben')
    client = sign_in(ann)
    remember_computer(ann, 'a' * 64)
    remember_computer(ben, 'b' * 64)
    for _ in range(30):
        login_limits.by_phone_code_day.check_and_record(ann.pk)
        login_limits.by_phone_code.check_and_record(ann.pk)

    with django_capture_on_commit_callbacks(execute=True):
        assert change_password(client).status_code == 204

    assert list(KnownComputer.objects.values_list('user_id', flat=True)) == [ben.pk]
    assert not login_limits.by_phone_code.is_rate_limited(ann.pk)
    assert not login_limits.by_phone_code_day.is_rate_limited(ann.pk)


def test_a_wrong_own_password_change_leaves_session_and_computers(ann):
    """A refusal writes nothing and sends no cookie."""
    client = sign_in(ann)
    remember_computer(ann)
    response = client.post(PASSWORD_URL, {'current_password': 'not-the-password-1', 'new_password': NEW}, format='json')
    assert response.status_code == 400 and 'sessionid' not in response.cookies
    assert KnownComputer.objects.filter(user=ann).exists()
    assert client.get(USER_URL).status_code == 200
