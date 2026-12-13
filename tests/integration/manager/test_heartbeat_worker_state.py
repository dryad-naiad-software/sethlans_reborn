# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker management: the heartbeat's hooks (WM-GATE-5, WM-NM-6, WM-PA-2,
WM-GATE-4, WM-ST-2).

The ``hold`` and ``hostname`` reports, the name request (``seq`` rules, the
result in the answer, the ``worker_renamed`` alert), a heartbeat racing a
Remove, and the writers of the new columns: a heartbeat touches none of the
fields only an admin action or enrollment writes.
"""

import pytest
from django.utils import timezone

from workers.models import Notification, Worker

from .token_admin_helpers import HEARTBEAT_URL

pytestmark = pytest.mark.django_db
REGISTRATION = {'os': 'Linux', 'ip_address': '10.0.0.5', 'available_tools': {}}


@pytest.fixture
def beat(make_worker_client):
    """``(worker, post)`` where ``post(**body)`` sends a heartbeat of the worker (hostname filled in)."""
    worker, client, _token = make_worker_client('beat-host')

    def post(**body):
        body.setdefault('hostname', worker.hostname)
        return client.post(HEARTBEAT_URL, body, format='json')
    return worker, post


def _result(response):
    assert response.status_code == 200, response.content
    return response.json().get('name_request_result')


class TestHoldAndHostname:
    @pytest.mark.parametrize('extra', [{}, REGISTRATION], ids=['periodic', 'registration'])
    def test_the_hold_is_stored_and_shown_by_name(self, beat, extra):
        """WM-PA-2: both handlers store ``hold``; the shown status follows it."""
        worker, post = beat

        response = post(hold='in_use', **extra)

        assert response.json()['hold'] == 'in_use'
        assert response.json()['status'] == 'IN_USE'
        assert Worker.objects.get(pk=worker.pk).hold == 'in_use'

    @pytest.mark.parametrize('extra', [{}, REGISTRATION], ids=['periodic', 'registration'])
    @pytest.mark.parametrize('hold', [None, 'sleeping', 7, ['paused']], ids=['absent', 'unknown', 'number', 'list'])
    def test_an_absent_or_unknown_hold_is_stored_null(self, beat, extra, hold):
        """WM-PA-2: absent or unknown means null, so a worker that stops reporting a hold clears it."""
        worker, post = beat
        Worker.objects.filter(pk=worker.pk).update(hold='paused')
        body = {'hold': hold} if hold is not None else {}

        post(**body, **extra)

        assert Worker.objects.get(pk=worker.pk).hold is None

    @pytest.mark.parametrize('extra', [{}, REGISTRATION], ids=['periodic', 'registration'])
    def test_a_changed_hostname_is_stored(self, beat, extra):
        """WM-NM-2: both handlers write the hostname (information only)."""
        worker, post = beat

        assert post(hostname='renamed-box', **extra).status_code == 200

        assert Worker.objects.get(pk=worker.pk).hostname == 'renamed-box'


class TestNameRequest:
    def test_a_free_name_is_applied_and_answered(self, beat):
        """WM-NM-6: written with its seq, the answer carries the current name and ``applied``."""
        worker, post = beat

        response = post(name_request={'seq': 3, 'name': '  Render   One '})

        assert _result(response) == {'seq': 3, 'result': 'applied'}
        assert response.json()['name'] == 'Render One'
        row = Worker.objects.get(pk=worker.pk)
        assert (row.name, row.name_key, row.name_request_seq) == ('Render One', 'render one', 3)

    def test_an_equal_seq_is_a_duplicate_and_writes_nothing(self, beat):
        """WM-NM-6: a name request with the seq already seen is a duplicate and writes nothing."""
        worker, post = beat
        post(name_request={'seq': 3, 'name': 'First'})

        result = _result(post(name_request={'seq': 3, 'name': 'Other'}))

        assert result == {'seq': 3, 'result': 'applied'}
        assert Worker.objects.get(pk=worker.pk).name == 'First'

    def test_a_smaller_seq_is_stale_and_carries_the_rows_seq(self, beat):
        """WM-NM-6: the worker raises its counter past the row's seq."""
        worker, post = beat
        post(name_request={'seq': 5, 'name': 'First'})

        response = post(name_request={'seq': 2, 'name': 'Older'})

        assert _result(response) == {'seq': 2, 'result': 'stale', 'name_request_seq': 5}
        assert response.json()['name'] == 'First'

    def test_a_name_another_worker_uses_is_taken_and_not_recorded(self, beat, make_worker_client):
        """WM-NM-6: neither applied nor recorded (the seq stays), no suffix."""
        worker, post = beat
        other, _c, _t = make_worker_client('holder')

        response = post(name_request={'seq': 4, 'name': other.name.upper()})

        assert _result(response) == {'seq': 4, 'result': 'taken'}
        row = Worker.objects.get(pk=worker.pk)
        assert (row.name, row.name_request_seq) == ('beat-host', 0)

    @pytest.mark.parametrize('name', ['', '...', 'a/b', 'x' * 64, 7, None])
    def test_an_invalid_name_is_answered_invalid_and_not_recorded(self, beat, name):
        """WM-NM-6: an invalid requested name is answered invalid and not recorded."""
        worker, post = beat

        assert _result(post(name_request={'seq': 1, 'name': name})) == {'seq': 1, 'result': 'invalid'}

        assert Worker.objects.get(pk=worker.pk).name_request_seq == 0

    @pytest.mark.parametrize('seq', [True, '5', 5.0, 0, -1, 2 ** 63, None, [1]],
                             ids=['bool', 'string', 'float', 'zero', 'negative', 'too-big', 'null', 'list'])
    def test_a_seq_that_is_not_a_strict_integer_in_range_is_ignored(self, beat, seq):
        """WM-NM-6: a malformed request gives no result and writes nothing."""
        worker, post = beat

        response = post(name_request={'seq': seq, 'name': 'Sneaky'})

        assert response.status_code == 200
        assert _result(response) is None
        assert Worker.objects.get(pk=worker.pk).name == 'beat-host'

    @pytest.mark.parametrize('request_value', ['Sneaky', ['x'], 5])
    def test_a_name_request_that_is_not_an_object_is_ignored(self, beat, request_value):
        """WM-NM-6: a name request that is not an object is ignored."""
        worker, post = beat

        assert _result(post(name_request=request_value)) is None

        assert Worker.objects.get(pk=worker.pk).name == 'beat-host'

    @pytest.mark.parametrize('extra', [{}, REGISTRATION], ids=['periodic', 'registration'])
    def test_neither_handler_saves_the_name_columns(self, beat, extra, monkeypatch):
        """WM-NM-6: ``update_fields`` never lists ``name`` or ``name_key``, so a stale bound row cannot revert a rename."""
        from workers.views import heartbeat
        saved = []
        real = heartbeat.save_reported_fields

        def record(row, fields):
            saved.append(list(fields))
            return real(row, fields)

        monkeypatch.setattr(heartbeat, 'save_reported_fields', record)
        _worker, post = beat

        post(name_request={'seq': 1, 'name': 'Asked'}, **extra)

        assert len(saved) == 1
        assert not {'name', 'name_key', 'name_request_seq', 'approval', 'disabled_at'} & set(saved[0])

    def test_a_removed_row_is_401_from_the_name_hook(self, beat, monkeypatch):
        """WM-GATE-4: the row is removed between the token check and the hook: 401, not a 500."""
        worker, post = beat
        from workers.views import heartbeat_worker_state
        real = heartbeat_worker_state.lock_own_rows

        def remove_then_lock(queryset, *related, **kwargs):
            Worker.objects.filter(pk=worker.pk).delete()
            return real(queryset, *related, **kwargs)

        monkeypatch.setattr(heartbeat_worker_state, 'lock_own_rows', remove_then_lock)

        response = post(name_request={'seq': 1, 'name': 'Gone'})

        assert response.status_code == 401
        assert response['WWW-Authenticate'] == 'Token'


class TestRenamedAlert:
    def _accept(self, worker):
        Worker.objects.filter(pk=worker.pk).update(approval='accepted')

    def test_an_accepted_workers_own_rename_raises_the_alert(self, beat):
        """WM-NM-6, WM-AL-1: "<old> renamed itself to <new>", with the old name kept apart and a uuid link."""
        worker, post = beat
        post(name_request={'seq': 1, 'name': 'New Name'})

        [alert] = Notification.objects.all()
        assert alert.kind == 'worker_renamed'
        assert (alert.worker_name, alert.previous_name) == ('New Name', 'beat-host')
        assert alert.message == 'beat-host renamed itself to New Name'
        assert alert.link == f'/workers/{worker.uuid}'
        assert alert.worker_id == worker.pk and alert.acknowledged_at is None

    def test_a_second_rename_updates_the_open_alert_and_keeps_the_previous_name(self, beat):
        """WM-AL-1: a second rename updates the open alert and keeps the previous name."""
        worker, post = beat
        post(name_request={'seq': 1, 'name': 'Second'})

        post(name_request={'seq': 2, 'name': 'Third'})

        [alert] = Notification.objects.all()
        assert (alert.worker_name, alert.previous_name) == ('Third', 'beat-host')

    def test_an_acknowledged_alert_is_followed_by_a_new_one(self, beat):
        """WM-AL-1: a rename after an acknowledged alert opens a new alert."""
        worker, post = beat
        post(name_request={'seq': 1, 'name': 'Second'})
        Notification.objects.update(acknowledged_at=timezone.now())

        post(name_request={'seq': 2, 'name': 'Third'})

        assert Notification.objects.count() == 2

    def test_no_alert_for_a_pending_worker_an_admin_rename_or_a_refused_name(self, beat, admin_client, make_worker_client):
        """WM-AL-1: no renamed alert for a pending worker, an admin rename or a refused name."""
        worker, post = beat
        Worker.objects.filter(pk=worker.pk).update(approval='pending')
        post(name_request={'seq': 1, 'name': 'Pending Name'})
        Worker.objects.filter(pk=worker.pk).update(approval='accepted')
        admin_client.post(f'{HEARTBEAT_URL}{worker.uuid}/rename/', {'name': 'Admin Set'}, format='json')
        other, _c, _t = make_worker_client('holder')
        post(name_request={'seq': 2, 'name': other.name})

        assert Notification.objects.count() == 0


class TestWriters:
    def test_a_heartbeat_writes_none_of_the_admin_or_enrollment_fields(self, beat):
        """WM-ST-2: approval, disable, identity and offline state belong to other writers."""
        worker, post = beat
        fields = ('uuid', 'approval', 'accepted_at', 'accepted_by_id', 'disabled_at', 'disabled_by_id', 'offline_since',
                  'machine_id_hash', 'enroll_ip', 'first_ip', 'first_seen', 'name', 'name_key', 'name_request_seq',
                  'user_id')
        before = Worker.objects.filter(pk=worker.pk).values(*fields).get()

        post(hold='paused')
        post(hold='paused', **REGISTRATION)

        assert Worker.objects.filter(pk=worker.pk).values(*fields).get() == before

    def test_the_heartbeat_does_not_write_is_active(self, beat):
        """WM-ST-3: the retired column is left alone."""
        worker, post = beat
        Worker.objects.filter(pk=worker.pk).update(is_active=False)

        post()
        post(**REGISTRATION)

        assert Worker.objects.get(pk=worker.pk).is_active is False


class TestRowRemovedWhileInFlight:
    def test_a_save_that_affects_no_row_is_401(self, beat, monkeypatch):
        """WM-GATE-4: a heartbeat racing a Remove answers 401, not a 500 from ``save(update_fields=...)``."""
        worker, post = beat
        from workers.views import heartbeat

        real = heartbeat.apply_reported_state

        def remove_then_report(row, data):
            Worker.objects.filter(pk=row.pk).delete()
            return real(row, data)

        monkeypatch.setattr(heartbeat, 'apply_reported_state', remove_then_report)

        assert post().status_code == 401
