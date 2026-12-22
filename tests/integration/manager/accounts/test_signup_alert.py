# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-WEB-5, UR-SI-5: the bell alert of a sign-up waiting for approval (kind ``user_pending``)."""
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from workers.constants_worker import NotificationKind
from workers.models import Account, Notification
from workers.services import sign_up as sign_up_service
from workers.services import worker_watch_cleanup as cleanup

from .helpers import make_user, sign_in
from .test_sign_up import settings_are, sign_up

pytestmark = pytest.mark.django_db
User = get_user_model()
KIND = NotificationKind.USER_PENDING


@pytest.fixture
def boss():
    return make_user('boss', staff=True)


def alerts():
    return Notification.objects.filter(kind=KIND)


def test_a_pending_sign_up_makes_one_alert_with_the_username():
    """UR-WEB-5, UR-SI-5: one open alert, the username in its own field, link /users, no machine named."""
    settings_are(approval=True)
    assert sign_up('newbie').status_code == 201
    row = alerts().get()
    user = User.objects.get(username='newbie')
    assert (row.user_name, row.message, row.link, row.user_id) == (
        'newbie', 'newbie asks for an account', '/users', user.pk)
    assert row.acknowledged_at is None and row.worker_name == '' and row.worker_id is None


def test_a_sign_up_without_approval_makes_no_alert():
    """UR-WEB-5, UR-SI-5: an account that is active at once needs nobody's answer."""
    settings_are(approval=False)
    assert sign_up('newbie').status_code == 201
    assert not alerts().exists()


def test_a_refused_sign_up_makes_no_alert():
    """UR-SI-5: a taken name is refused and leaves no alert."""
    settings_are(approval=True)
    make_user('newbie')
    assert sign_up('newbie').status_code == 400
    assert not alerts().exists()


def _waiting():
    settings_are(approval=True)
    assert sign_up('newbie').status_code == 201
    return User.objects.get(username='newbie')


def test_approve_clears_the_alert(boss):
    """UR-WEB-5: approving the account acknowledges its alert (the row stays for the history)."""
    waiting = _waiting()
    assert sign_in(boss).post(f'/api/users/{waiting.pk}/approve/').status_code == 200
    assert alerts().get().acknowledged_at is not None


def test_reject_clears_the_alert(boss):
    """UR-WEB-5: rejecting the account acknowledges its alert and keeps the copied name."""
    waiting = _waiting()
    assert sign_in(boss).post(f'/api/users/{waiting.pk}/reject/').status_code == 204
    row = alerts().get()
    assert row.acknowledged_at is not None and row.user_name == 'newbie' and row.user_id is None


def test_delete_clears_the_alert(boss):
    """UR-WEB-5: deleting a still-pending account acknowledges its alert."""
    waiting = _waiting()
    assert sign_in(boss).delete(f'/api/users/{waiting.pk}/').status_code == 200
    assert alerts().get().acknowledged_at is not None


def test_removing_an_old_pending_account_clears_the_alert():
    """UR-WEB-5, UR-SI-5: the 30-day removal acknowledges the alerts of the accounts it removes."""
    _waiting()
    Account.objects.filter(user__username='newbie').update(
        created_at=timezone.now() - sign_up_service.PENDING_LIFETIME - timedelta(days=1))
    assert sign_up_service.remove_stale_pending() == 1
    assert alerts().get().acknowledged_at is not None


def test_the_cap_keeps_the_newest_alerts_and_leaves_other_kinds_alone():
    """UR-WEB-5: user_pending alerts are capped like the pending-worker ones, each kind in its own count."""
    Notification.objects.create(kind=NotificationKind.WORKER_PENDING, message='w', worker_name='w')
    for i in range(cleanup.PENDING_ALERT_CAP + 3):
        Notification.objects.create(kind=KIND, message=f'u{i}', user_name=f'u{i}', link='/users')
    assert cleanup.prune_notifications() == 3
    assert alerts().count() == cleanup.PENDING_ALERT_CAP
    assert Notification.objects.filter(kind=NotificationKind.WORKER_PENDING).count() == 1
    assert not alerts().filter(user_name='u0').exists()


def test_the_serialized_shape_and_the_listing_is_admin_only(boss):
    """UR-WEB-5: the alert carries user_name and link /users; a person gets 403 and sees nothing."""
    _waiting()
    row = sign_in(boss).get('/api/notifications/').json()
    row = row['results'][0] if isinstance(row, dict) else row[0]
    assert sorted(row) == sorted([
        'id', 'kind', 'message', 'worker_name', 'user_name', 'previous_name', 'link', 'worker_uuid',
        'created_at', 'acknowledged_at', 'acknowledged'])
    assert (row['kind'], row['user_name'], row['link'], row['worker_name'], row['worker_uuid']) == (
        'user_pending', 'newbie', '/users', '', None)
    person = sign_in(make_user('ann'))
    assert person.get('/api/notifications/').status_code == 403
    assert person.get('/api/notifications/unread-count/').status_code == 403


def test_the_schema_lists_the_kind_and_the_field():
    """UR-WEB-5: the OpenAPI schema carries the new kind and the user_name field."""
    from drf_spectacular.generators import SchemaGenerator
    schema = SchemaGenerator().get_schema(request=None, public=True)['components']['schemas']
    assert 'user_pending' in schema['NotificationKindEnum']['enum']
    assert 'user_name' in schema['Notification']['properties']
