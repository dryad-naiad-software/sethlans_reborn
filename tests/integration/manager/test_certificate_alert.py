# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The alert for a replaced manager certificate (#932)."""
import pytest
from django.contrib.auth import get_user_model
from django.db import OperationalError

from sethlans_manager import runtime_state
from workers.models import ClientToken, ManagerSettings, Notification, Worker
from workers.services import certificate_alert

pytestmark = pytest.mark.django_db
OLD, NEW, THIRD = 'a' * 64, 'b' * 64, 'c' * 64


@pytest.fixture
def start(monkeypatch):
    """One start of the manager with a certificate; gives the open alerts after it."""
    def run(fingerprint):
        monkeypatch.setattr(runtime_state, 'cert_fingerprint', fingerprint)
        certificate_alert.check_for_server()
        return list(Notification.objects.filter(
            kind='certificate_changed', acknowledged_at__isnull=True).values_list('pk', flat=True))
    return run


@pytest.fixture
def machine():
    return Worker.objects.create(hostname='node')


def dismiss():
    Notification.objects.update(acknowledged_at='2027-01-01T00:00Z')


def clear_all():
    Notification.objects.all().delete()


def test_the_first_start_and_an_unchanged_certificate_raise_nothing(start, machine):
    """#932: the first fingerprint is only kept."""
    assert start(OLD) == start(OLD) == []
    assert ManagerSettings.objects.get(pk=1).known_certificate == OLD


def test_another_certificate_raises_one_alert_until_the_old_one_is_back(start, machine):
    """#932: one alert over several starts, both ways out in it; the old files clear it."""
    start(OLD)
    alert = start(NEW)
    assert len(alert) == 1 and start(NEW) == alert
    row = Notification.objects.get()
    assert row.link == '/workers'
    assert 'from a backup and restart' in row.message and 'or add those machines' in row.message
    assert start(OLD) == [] and start(OLD) == []
    assert Notification.objects.count() == 1


def test_a_third_certificate_replaces_the_open_alert(start, machine):
    """#932: one open alert; the first certificate is still the one that helps."""
    start(OLD)
    second = start(NEW)
    third = start(THIRD)
    assert len(third) == 1 and third != second
    assert start(OLD) == []


@pytest.mark.parametrize('leave', [dismiss, clear_all])
def test_a_dismissed_alert_stays_away(start, machine, leave):
    """#932: later starts keep quiet, and the new certificate is then the one a later change is measured by."""
    start(OLD)
    start(NEW)
    leave()
    assert start(NEW) == start(NEW) == []
    assert len(start(OLD)) == 1


@pytest.mark.parametrize('leave', [dismiss, clear_all])
def test_the_old_certificate_after_a_dismissed_alert_raises_nothing(start, machine, leave):
    """#932: an admin reads the alert, puts the old files back and restarts."""
    start(OLD)
    start(NEW)
    leave()
    assert start(OLD) == []


def test_nobody_who_trusts_it_no_alert(start):
    """#932: no machine and no connected computer; the new certificate is the known one."""
    start(OLD)
    assert start(NEW) == []
    Worker.objects.create(hostname='node')
    assert start(NEW) == []


def test_the_local_worker_alone_raises_nothing(start):
    """#932: the start gives it the new fingerprint by itself."""
    Worker.objects.create(hostname='here', set_up_with_manager=True)
    start(OLD)
    assert start(NEW) == []


def test_a_connected_computer_alone_is_enough(start):
    """#932: the editor plug-ins trust the certificate too."""
    user = get_user_model().objects.create_user('ann')
    ClientToken.objects.create(user=user, client_kind='blender', name='desk', key_hash='0' * 64,
                               key_prefix='sbt_', client_version='1.0.0', host_version='4.5.0')
    start(OLD)
    assert len(start(NEW)) == 1


def test_a_database_error_does_not_stop_the_start(start, monkeypatch):
    """#932: the manager starts without the check."""
    monkeypatch.setattr(certificate_alert, 'repeat_at_start', lambda step: (_ for _ in ()).throw(OperationalError('away')))
    assert start(OLD) == []


def test_the_schema_lists_both_kinds():
    """#932: the web app's types come from the schema."""
    from drf_spectacular.generators import SchemaGenerator
    schema = SchemaGenerator().get_schema(request=None, public=True)['components']['schemas']
    assert {'disk_low', 'certificate_changed'} <= set(schema['NotificationKindEnum']['enum'])
