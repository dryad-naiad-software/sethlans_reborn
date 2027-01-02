# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker management: the Worker model's new fields and name rules, the
state predicates, the Notification model and the worker user reuse rule
(WM-ST-1, WM-ST-3, WM-NM-1, WM-NM-2, WM-NM-3, WM-NM-4, WM-AL-1).
"""

import uuid
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from workers.constants_worker import NotificationKind, WorkerApproval, WorkerHold
from workers.models import Notification, Worker
from workers.services import worker_names
from workers.services.worker_users import _is_reusable_worker_user, get_or_create_worker_user
from workers.services.worker_watch_cleanup import _CAPPED_KINDS
from workers.worker_states import accepted_q, eligible_q

User = get_user_model()
pytestmark = pytest.mark.django_db


class TestNewRows:

    def test_a_new_row_has_the_documented_defaults(self):
        """WM-ST-1: pending, no disable, no machine id, no hold, its own uuid."""
        worker = Worker.objects.create(hostname='fresh')
        worker.refresh_from_db()
        assert worker.approval == WorkerApproval.PENDING
        assert (worker.accepted_at, worker.accepted_by, worker.disabled_at, worker.disabled_by) == (None,) * 4
        assert (worker.offline_since, worker.machine_id_hash, worker.enroll_ip, worker.first_ip,
                worker.hold) == (None,) * 5
        assert worker.name_request_seq == 0
        assert isinstance(worker.uuid, uuid.UUID)
        assert abs(worker.first_seen - timezone.now()) < timedelta(seconds=30)

    def test_every_row_gets_its_own_uuid(self):
        """WM-NM-1: the uuid is unique per row."""
        rows = [Worker.objects.create(hostname=f'h{n}') for n in range(3)]
        assert len({row.uuid for row in rows}) == 3

    def test_the_uuid_is_not_editable(self):
        """WM-NM-1: never written after the insert."""
        assert Worker._meta.get_field('uuid').editable is False

    def test_hostname_is_not_unique(self):
        """WM-NM-2: two workers may report one hostname."""
        first = Worker.objects.create(hostname='same')
        second = Worker.objects.create(hostname='same')
        assert first.pk != second.pk
        assert Worker.objects.filter(hostname='same').count() == 2

    def test_the_hostname_column_has_no_unique_index(self):
        """WM-NM-2: the schema, not only the ORM, allows it."""
        with connection.cursor() as cursor:
            constraints = connection.introspection.get_constraints(cursor, 'workers_worker')
        unique = [c['columns'] for c in constraints.values() if c['unique']]
        assert ['hostname'] not in unique

    def test_str_is_the_name_and_ordering_is_the_name_key(self):
        """WM-NM-9, WM-NM-2: ``__str__`` is the name; rows come back ordered by ``name_key``."""
        Worker.objects.create(hostname='z-host', name='Zed')
        Worker.objects.create(hostname='a-host', name='apple')
        Worker.objects.create(hostname='m-host', name='Mid')
        assert [str(worker) for worker in Worker.objects.all()] == ['apple', 'Mid', 'Zed']
        assert Worker._meta.ordering == ['name_key']


class TestNameOnInsert:
    """WM-NM-3, WM-NM-4: a row without a name gets one from its hostname."""

    def test_name_comes_from_the_hostname_and_key_is_written_with_it(self):
        worker = Worker.objects.create(hostname='Render-01')
        assert (worker.name, worker.name_key) == ('Render-01', 'render-01')

    def test_a_taken_name_gets_the_next_free_suffix(self):
        """WM-NM-4: a second computer with the same hostname is "<name> (2)"."""
        names = [Worker.objects.create(hostname='ubuntu').name for _ in range(3)]
        assert names == ['ubuntu', 'ubuntu (2)', 'ubuntu (3)']

    def test_a_case_only_difference_counts_as_taken(self):
        """WM-NM-3: uniqueness is case-insensitive."""
        Worker.objects.create(hostname='Box')
        assert Worker.objects.create(hostname='box').name == 'box (2)'

    def test_an_explicit_name_is_kept_and_keyed(self):
        worker = Worker.objects.create(hostname='h', name='Studio PC')
        assert (worker.name, worker.name_key) == ('Studio PC', 'studio pc')

    def test_duplicate_name_key_is_refused_by_the_database(self):
        """WM-NM-3: the unique ``name_key`` is the backstop for races."""
        Worker.objects.create(hostname='a', name='Same')
        with pytest.raises(IntegrityError), transaction.atomic():
            Worker.objects.create(hostname='b', name='SAME')

    def test_an_unsuitable_hostname_still_gives_a_valid_name(self):
        worker = Worker.objects.create(hostname='...')
        assert worker.name == 'worker'

    def test_the_suffix_search_is_one_query(self):
        """WM-NM-4: one ``name_key__in`` query over the candidate keys, however many are taken."""
        for _ in range(5):
            Worker.objects.create(hostname='busy')
        with CaptureQueriesContext(connection) as queries:
            free = worker_names.free_name('busy', Worker.objects.all())
        assert free == 'busy (6)'
        assert len(queries) == 1
        assert 'name_key' in queries[0]['sql']

    def test_machine_id_hash_is_unique_but_null_repeats(self):
        """WM-ST-1: NULLs are distinct in the unique index; a real hash is unique."""
        Worker.objects.create(hostname='a')
        Worker.objects.create(hostname='b')
        Worker.objects.create(hostname='c', machine_id_hash='ab' * 32)
        with pytest.raises(IntegrityError), transaction.atomic():
            Worker.objects.create(hostname='d', machine_id_hash='ab' * 32)

    def test_updating_a_row_does_not_rename_it(self):
        """WM-ST-2: only the name writers change ``name``; a plain save does not."""
        worker = Worker.objects.create(hostname='stay')
        Worker.objects.filter(pk=worker.pk).update(name='Chosen', name_key='chosen')
        worker.refresh_from_db()
        worker.hostname = 'moved'
        worker.save(update_fields=['hostname'])
        worker.refresh_from_db()
        assert (worker.name, worker.name_key) == ('Chosen', 'chosen')


class TestStatePredicates:
    """WM-ST-3: ``eligible_q`` and ``accepted_q``."""

    @pytest.fixture
    def rows(self):
        admin = User.objects.create_user('pred-admin')
        now = timezone.now()
        return {
            'pending': Worker.objects.create(hostname='pending'),
            'accepted': Worker.objects.create(hostname='accepted', approval='accepted'),
            'disabled': Worker.objects.create(hostname='disabled', approval='accepted',
                                              disabled_at=now, disabled_by=admin),
            'pending_disabled': Worker.objects.create(hostname='pd', disabled_at=now),
        }

    def test_accepted_q_ignores_the_disabled_state(self, rows):
        found = set(Worker.objects.filter(accepted_q()).values_list('hostname', flat=True))
        assert found == {'accepted', 'disabled'}

    def test_eligible_q_is_accepted_and_not_disabled(self, rows):
        found = set(Worker.objects.filter(eligible_q()).values_list('hostname', flat=True))
        assert found == {'accepted'}

    def test_prefix_reaches_the_worker_through_a_relation(self, rows):
        for key, worker in rows.items():
            Notification.objects.create(kind='worker_online', message=key, worker=worker)
        eligible = Notification.objects.filter(eligible_q('worker__')).values_list('message', flat=True)
        accepted = Notification.objects.filter(accepted_q('worker__')).values_list('message', flat=True)
        assert set(eligible) == {'accepted'}
        assert set(accepted) == {'accepted', 'disabled'}


class TestNotification:
    """WM-AL-1: the model keeps the worker's name when the worker is removed."""

    def test_fields_and_kinds(self):
        assert [kind.value for kind in NotificationKind] == [
            'worker_offline', 'worker_online', 'worker_pending', 'worker_renamed',
            'user_pending', 'disk_low', 'certificate_changed', 'sign_in_guessing']
        worker = Worker.objects.create(hostname='alerted')
        alert = Notification.objects.create(
            kind=NotificationKind.WORKER_PENDING, message='alerted is waiting for approval',
            worker_name=worker.name, link=f'/workers/{worker.uuid}', worker=worker)
        alert.refresh_from_db()
        assert (alert.previous_name, alert.acknowledged_at) == (None, None)
        assert alert.created_at is not None

    def test_every_kind_has_a_cap(self):
        """A kind without a cap would fill the table without end."""
        capped = [kind for kinds, _ in _CAPPED_KINDS for kind in kinds]
        assert sorted(capped) == sorted(NotificationKind)

    def test_removing_the_worker_keeps_the_alert_and_its_name(self):
        worker = Worker.objects.create(hostname='gone')
        alert = Notification.objects.create(
            kind='worker_offline', message='gone has gone offline', worker_name='gone', worker=worker)
        worker.delete()
        alert.refresh_from_db()
        assert alert.worker_id is None
        assert alert.worker_name == 'gone'

    def test_message_is_not_length_limited(self):
        """WM-AL-1: ``message`` is a TextField."""
        long_text = 'x' * 5000
        alert = Notification.objects.create(kind='worker_online', message=long_text)
        alert.refresh_from_db()
        assert alert.message == long_text

    def test_acknowledged_at_is_indexed(self):
        assert Notification._meta.get_field('acknowledged_at').db_index is True


class TestWorkerUserReuse:
    """WM-NM-2: "linked to no other worker" compares the worker's pk, not its hostname."""

    @staticmethod
    def _user_for(worker, username='worker_x'):
        user = User.objects.create_user(username=username)
        user.set_unusable_password()
        user.save()
        Worker.objects.filter(pk=worker.pk).update(user=user)
        return User.objects.get(pk=user.pk)

    def test_unlinked_user_is_reusable(self):
        user = User.objects.create_user('worker_free')
        user.set_unusable_password()
        user.save()
        assert _is_reusable_worker_user(user, None) is True

    def test_user_of_the_same_worker_is_reusable(self):
        worker = Worker.objects.create(hostname='mine')
        assert _is_reusable_worker_user(self._user_for(worker), worker.pk) is True

    def test_user_of_another_worker_with_the_same_hostname_is_not_reusable(self):
        """Two workers may share a hostname now; only the pk tells them apart."""
        owner = Worker.objects.create(hostname='twin')
        other = Worker.objects.create(hostname='twin')
        user = self._user_for(owner)
        assert _is_reusable_worker_user(user, owner.pk) is True
        assert _is_reusable_worker_user(user, other.pk) is False
        assert _is_reusable_worker_user(user, None) is False

    @pytest.mark.parametrize('flags', [{'is_staff': True}, {'is_superuser': True}])
    def test_staff_and_superuser_are_never_reusable(self, flags):
        user = User.objects.create_user('worker_op', **flags)
        user.set_unusable_password()
        user.save()
        assert _is_reusable_worker_user(user, None) is False

    def test_user_with_a_password_is_never_reusable(self):
        user = User.objects.create_user('worker_pw', password='secret-pw-123')
        assert _is_reusable_worker_user(user, None) is False

    def test_get_or_create_skips_a_user_of_another_worker(self):
        owner = Worker.objects.create(hostname='twin')
        self._user_for(owner, username='worker_twin')
        created = get_or_create_worker_user(User, 'worker_twin', None)
        assert created.username == 'worker_twin_1'
        assert get_or_create_worker_user(User, 'worker_twin', owner.pk).username == 'worker_twin'

    def test_two_privileged_names_are_both_skipped(self):
        """#222: staff ``worker_X`` and ``worker_X_1`` give ``worker_X_2``."""
        for name in ('worker_box', 'worker_box_1'):
            User.objects.create_user(name, is_staff=True)
        assert get_or_create_worker_user(User, 'worker_box', None).username == 'worker_box_2'


class TestHold:

    def test_hold_choices(self):
        """WM-ST-1: the hold choices are the three reported values."""
        assert [hold.value for hold in WorkerHold] == ['paused', 'outside_hours', 'in_use']
