# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-SI-5: sign up."""
import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from workers.models import Account, AccountApproval, ManagerSettings
from workers.services import signup_limits

from .helpers import LOGIN_URL, PASSWORD, browser, make_user, needs_case_distinct_usernames

pytestmark = pytest.mark.django_db
URL = '/api/auth/signup/'
User = get_user_model()


def settings_are(enabled=True, approval=True):
    ManagerSettings.objects.filter(pk=1).update(signup_enabled=enabled, signup_needs_approval=approval)


def sign_up(username='newbie', client=None, address='10.1.1.1', **body):
    body = {'username': username, 'password': PASSWORD, **body}
    return (client or browser()).post(URL, body, format='json', REMOTE_ADDR=address)


def test_off_is_404_and_get_says_so():
    """UR-SI-5: a new install has sign-up off; POST is 404 and writes nothing; GET answers anyone."""
    client = APIClient()
    assert client.get(URL).json() == {'enabled': False, 'needs_approval': True}
    off = sign_up()
    assert (off.status_code, off.json()['code']) == (404, 'signup_off')
    assert not User.objects.filter(username='newbie').exists()


@pytest.mark.parametrize('approval, state, active, row', [
    pytest.param(True, 'pending', False, AccountApproval.PENDING, id='waits-for-an-admin'),
    pytest.param(False, 'active', True, AccountApproval.APPROVED, id='straight-in'),
])
def test_both_approval_settings(approval, state, active, row):
    """UR-SI-5: 201 with the state; a pending user is inactive; the sign-in then follows (UR-SI-1)."""
    settings_are(approval=approval)
    assert APIClient().get(URL).json() == {'enabled': True, 'needs_approval': approval}
    response = sign_up()
    assert (response.status_code, response.json()) == (201, {'state': state})
    user = User.objects.get(username='newbie')
    assert (user.is_active, user.account.approval, user.account.must_change_password) == (active, row, False)
    assert user.has_usable_password()
    signed = browser().post(LOGIN_URL, {'username': 'newbie', 'password': PASSWORD}, format='json')
    assert signed.status_code == (200 if active else 403)


def test_csrf_and_json_only():
    """UR-SI-5: no CSRF token is 403 csrf_failed; a form body is 415."""
    settings_are()
    refused = sign_up(client=APIClient(enforce_csrf_checks=True))
    assert (refused.status_code, refused.json()['code']) == (403, 'csrf_failed')
    assert browser().post(URL, {'username': 'newbie', 'password': PASSWORD}).status_code == 415


@pytest.mark.parametrize('body, field', [
    pytest.param({'extra': 1}, 'extra', id='unknown-key'),
    pytest.param({'username': 'ab'}, 'username', id='short-name'),
    pytest.param({'username': 'Worker_1'}, 'username', id='reserved-prefix'),
    pytest.param({'username': 'bj\u00f6rn'}, 'username', id='not-ascii'),
    pytest.param({'username': 5}, 'username', id='not-a-string'),
    pytest.param({'password': 'short'}, 'password', id='weak-password'),
    pytest.param({'email': 'nope'}, 'email', id='bad-email'),
    pytest.param({'username': 'taken'}, 'username', id='taken'),
    pytest.param({'username': 'TAKEN'}, 'username', id='taken-other-case'),
])
def test_field_errors_are_400_and_nothing_is_made(body, field):
    """UR-SI-5, UR-AC-4, UR-AC-5: each bad body is a 400 naming the field."""
    settings_are()
    make_user('taken')
    before = User.objects.count()
    response = sign_up(**body)
    assert response.status_code == 400
    assert field in response.json()
    assert User.objects.count() == before


@needs_case_distinct_usernames
def test_two_names_that_differ_by_case_make_one_account():
    """UR-SI-5, UR-AC-4: the second of 'Ann' and 'ann' is the taken answer."""
    settings_are(approval=False)
    assert [sign_up(name).status_code for name in ('Ann1', 'ann1')] == [201, 400]
    assert Account.objects.filter(username_key='ann1').count() == 1


def test_attempts_per_address_are_counted_before_anything_else():
    """UR-SI-5: 30 attempts an hour per address (bad bodies count), the 31st is 429; another address is free."""
    settings_are()
    codes = [sign_up('x', address='10.1.1.1').status_code for _ in range(31)]
    assert codes[:30] == [400] * 30 and codes[30] == 429
    assert sign_up('fine-name', address='10.1.1.2').status_code == 201


def test_new_accounts_per_address_per_hour():
    """UR-SI-5: 5 new accounts an hour per address; the sixth is 429 and makes nothing."""
    settings_are()
    codes = [sign_up(f'person{n}').status_code for n in range(6)]
    assert codes == [201] * 5 + [429]
    assert sign_up('person9', address='10.1.1.2').status_code == 201


def test_one_ipv6_network_is_one_address():
    """UR-SI-5: an IPv6 address counts by its /64."""
    assert signup_limits.address_key('2001:db8:1:2:aaaa::1') == signup_limits.address_key('2001:db8:1:2:bbbb::9')
    assert signup_limits.address_key('2001:db8:1:3::1') != signup_limits.address_key('2001:db8:1:2::1')
    assert signup_limits.address_key('10.1.1.1') == '10.1.1.1'


def test_new_accounts_on_the_whole_farm_per_hour():
    """UR-SI-5: 50 new accounts an hour on the farm; 429 for the next, from any address."""
    settings_are()
    for _ in range(50):
        signup_limits.accounts_on_farm.record_attempt(signup_limits.FARM_KEY)
    response = sign_up()
    assert (response.status_code, response.json()['code']) == (429, 'too_many_accounts')


def test_pending_accounts_are_capped_and_old_ones_removed():
    """UR-SI-5: 100 pending at once, then 429; one older than 30 days is removed first, so a place is free."""
    settings_are()
    User.objects.bulk_create([User(username=f'wait{n:03d}', is_active=False) for n in range(100)])
    # MySQL does not set primary keys on bulk_create: read the rows back
    users = list(User.objects.filter(username__startswith='wait').order_by('username'))
    assert len(users) == 100
    Account.objects.bulk_create([Account(user=u, username_key=u.username, approval=AccountApproval.PENDING)
                                 for u in users])
    response = sign_up()
    assert (response.status_code, response.json()['code']) == (429, 'too_many_pending')
    Account.objects.filter(user=users[0]).update(created_at=timezone.now() - timezone.timedelta(days=31))
    assert sign_up().status_code == 201
    assert not User.objects.filter(pk=users[0].pk).exists()


def test_turned_off_between_the_check_and_the_transaction_is_404(mocker):
    """UR-SI-5: the settings are read again under the lock."""
    settings_are()
    from workers.views import sign_up as view
    real = view.service.settings_row

    def then_off():
        row = real()
        settings_are(enabled=False)
        return row

    mocker.patch.object(view.service, 'settings_row', then_off)
    assert sign_up().status_code == 404
    assert not User.objects.filter(username='newbie').exists()


def test_an_account_approved_after_the_stale_read_is_not_removed(mocker):
    """UR-SI-5: the stale users are locked first and re-read; one approved meanwhile stays."""
    settings_are()
    old = timezone.now() - timezone.timedelta(days=31)
    stale = make_user('stale', active=False, approval=AccountApproval.PENDING)
    gone = make_user('gone', active=False, approval=AccountApproval.PENDING)
    Account.objects.filter(user__in=[stale, gone]).update(created_at=old)
    from workers.services import sign_up as service
    real = service.lock_own_rows

    def approved_meanwhile(queryset, *related, **kw):
        if queryset.model is User:  # the stale users' lock, not the settings row's
            Account.objects.filter(user=stale).update(approval=AccountApproval.APPROVED)
        return real(queryset, *related, **kw)

    mocker.patch.object(service, 'lock_own_rows', approved_meanwhile)
    assert sign_up().status_code == 201
    assert User.objects.filter(pk=stale.pk).exists()
    assert not User.objects.filter(pk=gone.pk).exists()


def test_a_mapped_ipv4_address_counts_as_the_ipv4_one():
    """UR-SI-5: ::ffff:10.1.1.1 is the address 10.1.1.1, not a /64 of its own."""
    assert signup_limits.address_key('::ffff:10.1.1.1') == '10.1.1.1'
