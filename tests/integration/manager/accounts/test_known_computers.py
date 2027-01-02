# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Computers that are not asked for the code for 30 days."""
from datetime import timedelta

import pytest
from django.utils import timezone

from workers.models import KnownComputer
from workers.services.second_step import session_mark, state

from .helpers import LOGIN_URL, PASSWORD, PASSWORD_URL, USER_URL, browser, make_user, sign_in
from .second_step_helpers import half_signed_in, refused, send_password, sign_in_with_code, turn_on

pytestmark = pytest.mark.django_db
STATE_URL = '/api/auth/second-step/'
NEW = 'a-brand-new-passphrase-42'
DAYS_30 = timedelta(days=30)


@pytest.fixture
def ann():
    user = make_user('ann')
    turn_on(user)
    return user


def cookie_of(user):
    return f'sethlans_known_{user.pk}'


def signed_out_browser(client, *users):
    """A new browser session on the computer of ``client``: only the remembering cookies of ``users`` are left."""
    fresh = browser()
    for user in users:
        fresh.cookies[cookie_of(user)] = client.cookies[cookie_of(user)].value
    return fresh


def remembered(user, client=None):
    """A computer on which ``user`` asked not to be asked again, signed out."""
    return signed_out_browser(sign_in_with_code(user, client, remember=True), user)


def computers(client):
    return client.get(STATE_URL).json()['computers']


def test_a_remembered_computer_is_not_asked_for_the_code(ann):
    """The cookie goes to the sign-in routes only and out of reach of scripts; the database keeps its hash."""
    client = half_signed_in(ann)
    sign_in_with_code(ann, client, remember=True)
    cookie = client.cookies[cookie_of(ann)]
    row = KnownComputer.objects.get()
    assert {key: cookie[key] for key in ('path', 'secure', 'httponly', 'samesite', 'max-age')} == {
        'path': '/api/auth/login/', 'secure': True, 'httponly': True, 'samesite': 'Strict', 'max-age': 30 * 86400}
    assert len(cookie.value) >= 43 and cookie.value not in (row.token_hash, row.browser)
    KnownComputer.objects.update(last_used_at=row.created_at - timedelta(hours=1))

    again = signed_out_browser(client, ann)
    response = send_password(again, 'ann')

    assert response.status_code == 200 and cookie_of(ann) not in response.cookies
    assert again.get(USER_URL).status_code == 200
    used = KnownComputer.objects.get()
    assert used.last_used_at >= row.created_at and used.created_at == row.created_at


def test_without_the_tick_nothing_is_remembered(ann):
    """No row and no cookie."""
    client = sign_in_with_code(ann)
    assert cookie_of(ann) not in client.cookies
    assert not KnownComputer.objects.exists()


def test_it_counts_only_after_the_right_password(ann):
    """With a wrong one the answer is the plain 401, the row is not used and the cookie stays."""
    client = remembered(ann)
    before = KnownComputer.objects.get().last_used_at
    response = client.post(LOGIN_URL, {'username': 'ann', 'password': 'wrong-password-1'}, format='json')
    assert refused(response) == (401, 'invalid_credentials') and cookie_of(ann) not in response.cookies
    assert KnownComputer.objects.get().last_used_at == before


def test_two_people_in_one_browser_keep_their_own(ann):
    """Each has a cookie of their own, and the value of one is worth nothing for the other."""
    ben = make_user('ben')
    turn_on(ben)
    client = sign_in_with_code(ann, remember=True)
    send_password(client, 'ben')
    sign_in_with_code(ben, client, remember=True)
    for user in (ann, ben):
        assert send_password(signed_out_browser(client, ann, ben), user.username).status_code == 200
    swapped = browser()
    swapped.cookies[cookie_of(ben)] = client.cookies[cookie_of(ann)].value
    assert refused(send_password(swapped, 'ben')) == (403, 'second_step_required')


@pytest.mark.parametrize('age, asked', [(DAYS_30 - timedelta(minutes=1), False), (DAYS_30, True)],
                         ids=['day-30', 'day-31'])
def test_it_ends_after_thirty_days_and_using_it_does_not_extend_them(ann, age, asked):
    """Counted from the code; a cookie that no longer counts is taken away with the answer."""
    client = remembered(ann)
    KnownComputer.objects.update(created_at=timezone.now() - age)
    response = send_password(client, 'ann')
    assert response.status_code == (403 if asked else 200)
    assert (cookie_of(ann) in response.cookies) is asked
    if asked:
        gone = response.cookies[cookie_of(ann)]
        assert (gone.value, gone['max-age'], gone['path']) == ('', 0, '/api/auth/login/')


def own_password_change(user):
    client = sign_in_with_code(user)
    body = {'current_password': PASSWORD, 'new_password': NEW}
    assert client.post(PASSWORD_URL, body, format='json').status_code == 204


def admin_reset(user):
    boss = sign_in(make_user('boss', staff=True))
    assert boss.post(f'/api/users/{user.pk}/reset-password/', {'password': NEW}, format='json').status_code == 200


def off_and_on(user):
    boss = sign_in(make_user('boss', staff=True))
    for active in (False, True):
        assert boss.patch(f'/api/users/{user.pk}/', {'is_active': active}, format='json').status_code == 200


def replaced(user):
    state.clear(user.pk)
    turn_on(user)


@pytest.mark.parametrize('change, password', [
    (own_password_change, NEW), (admin_reset, NEW), (off_and_on, PASSWORD), (replaced, PASSWORD),
    (lambda user: session_mark.renew(user.pk), PASSWORD),
    (lambda user: KnownComputer.objects.update(password_state='x' * 64), PASSWORD),
], ids=['own-password', 'admin-reset', 'switched-off-and-on', 'replaced', 'other-mark', 'other-password-state'])
def test_it_ends_with_the_password_and_the_second_step_it_was_made_with(ann, change, password):
    """The row of an earlier password or phone is void, whether or not it was deleted."""
    client = remembered(ann)
    change(ann)
    response = client.post(LOGIN_URL, {'username': 'ann', 'password': password}, format='json')
    assert refused(response) == (403, 'second_step_required')


def test_an_eleventh_computer_takes_the_place_of_the_oldest(ann):
    """Ten per person; those of other people do not count."""
    ben = make_user('ben')
    turn_on(ben)
    remembered(ben)
    clients = [remembered(ann) for _ in range(11)]
    assert KnownComputer.objects.filter(user=ann).count() == 10
    assert KnownComputer.objects.filter(user=ben).count() == 1
    assert [send_password(client, 'ann').status_code for client in clients] == [403] + [200] * 10


def test_the_account_page_lists_them_and_says_which_one_is_this(ann):
    """Newest first, with a plain browser name, no address and no hash; also after a sign-in without a code."""
    first = half_signed_in(ann)
    first.defaults['HTTP_USER_AGENT'] = 'Mozilla/5.0 (Windows NT 10.0) Gecko/20100101 Firefox/140.0'
    sign_in_with_code(ann, first, remember=True)
    second = remembered(ann)
    assert send_password(second, 'ann').status_code == 200

    response = first.get(STATE_URL)
    answer = response.json()

    assert response['Cache-Control'] == 'private, no-store'
    assert (answer['on'], answer['backup_codes_left']) == (True, 10) and answer['turned_on_at']
    assert [(row['browser'], row['this_computer']) for row in answer['computers']] == [
        ('A browser', False), ('Firefox on Windows', True)]
    assert set(answer['computers'][0]) == {
        'id', 'browser', 'created_at', 'last_used_at', 'expires_at', 'this_computer'}
    assert [row['this_computer'] for row in computers(second)] == [True, False]
    KnownComputer.objects.update(created_at=timezone.now() - DAYS_30)
    assert computers(first) == []


def test_the_account_page_of_somebody_without_it():
    """Off: nothing to list."""
    assert sign_in(make_user('ben')).get(STATE_URL).json() == {
        'on': False, 'turned_on_at': None, 'backup_codes_left': 0, 'computers': []}


def test_forget_ends_the_remembering_and_not_the_running_session(ann):
    """Only one's own: that of another person answers as a missing one."""
    ben = make_user('ben')
    turn_on(ben)
    client = sign_in_with_code(ann, remember=True)
    (row,) = computers(client)
    url = f'{STATE_URL}computers/{row["id"]}/'

    assert refused(sign_in_with_code(ben).delete(url)) == (404, 'not_found')
    assert client.delete(url).status_code == 204

    assert client.get(USER_URL).status_code == 200
    assert refused(client.delete(url)) == (404, 'not_found')
    later = signed_out_browser(client, ann)
    assert refused(send_password(later, 'ann')) == (403, 'second_step_required')
