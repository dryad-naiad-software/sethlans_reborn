# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker management: the local-worker flag (WM-ENR-3), the
cleaned local hostname (WM-NM-2), Remove's lock order and 409 (WM-ADM-4), a
heartbeat racing a Remove (WM-GATE-4), the name fill of ``Worker.save()``
(WM-NM-4), the renamed alert text (WM-AL-1), the atomic guard of
``requeue_uncounted`` (WM-ADM-3), IPv6 zones (WM-ST-1), the typed ``uuid`` path
parameter and a pending worker's platform in the Blender cache (WM-ENR-2).
"""

import json
from types import SimpleNamespace

import pytest
from django.contrib.admin.sites import site
from django.test import Client
from rest_framework.authtoken.models import Token

from sethlans_manager import runtime_state
from workers.models import Job, JobStatus, Notification, SupportedBlenderVersion, Worker
from workers.services import worker_admin, worker_names
from workers.services.auto_enroll import auto_enroll_local_worker
from workers.services.blender_cache import wanted
from workers.services.worker_rows import parsed_ip
from workers.views.heartbeat_auth import bind_heartbeat_caller
from workers.views.stuck_jobs import requeue_uncounted

from .token_admin_helpers import HEARTBEAT_URL

pytestmark = pytest.mark.django_db


@pytest.fixture
def local_manager():
    """Runtime state of a fully started manager (auto-enrollment needs it)."""
    saved = (runtime_state.manager_id, runtime_state.cert_fingerprint)
    runtime_state.manager_id, runtime_state.cert_fingerprint = 'mgr-review-fixes', 'cc' * 32
    yield
    runtime_state.manager_id, runtime_state.cert_fingerprint = saved


class TestLocalWorkerFlag:
    def test_the_row_auto_enroll_creates_is_flagged_and_serialized(self, local_manager, admin_client):
        """WM-ENR-3: ``set_up_with_manager`` is True on the created row and read-only in the list."""
        auto_enroll_local_worker('local-box')

        worker = Worker.objects.get(hostname='local-box')
        assert worker.set_up_with_manager is True
        [row] = admin_client.get(HEARTBEAT_URL).json()
        assert row['set_up_with_manager'] is True

    def test_a_matched_row_is_flagged_too(self, local_manager, make_worker_client):
        """WM-ENR-3: a matched local row is flagged local too."""
        worker, _client, _token = make_worker_client('matched-box')
        assert worker.set_up_with_manager is False

        auto_enroll_local_worker('matched-box')

        worker.refresh_from_db()
        assert worker.set_up_with_manager is True

    def test_an_enrolled_remote_worker_is_not_flagged(self, make_worker_client, admin_client):
        """WM-ENR-3: an enrolled remote worker is not flagged local."""
        make_worker_client('remote-box')

        [row] = admin_client.get(HEARTBEAT_URL).json()

        assert row['set_up_with_manager'] is False

    def test_the_heartbeat_answer_does_not_carry_it(self, make_worker_client):
        """WM-ENR-3: the heartbeat answer does not carry the local flag."""
        _worker, client, _token = make_worker_client('answer-box')

        answer = client.post(HEARTBEAT_URL, {'hostname': 'answer-box'}, format='json').json()

        assert 'set_up_with_manager' not in answer.get('worker', answer)


class TestLocalHostnameIsCleaned:
    def test_a_non_conforming_hostname_gives_a_row_that_can_heartbeat(self, local_manager, monkeypatch):
        """WM-NM-2: the cleaned hostname passes the manager's own check on the first heartbeat."""
        monkeypatch.setattr('socket.gethostname', lambda: 'My Box_é!')

        envelope = auto_enroll_local_worker()

        assert envelope['hostname'] == 'My-Box_--'
        worker = Worker.objects.get()
        assert worker.hostname == 'My-Box_--'
        from rest_framework.test import APIClient
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {envelope['api_token']}")
        response = client.post(HEARTBEAT_URL, {'hostname': worker.hostname}, format='json')
        assert response.status_code == 200, response.content


class TestRemoveLockOrderAndEnabledAgain:
    def test_a_worker_enabled_meanwhile_is_not_deleted(self, make_worker_client, admin_client, monkeypatch):
        """WM-ADM-4: enabled again between Disable and the lock, 409 and nothing is deleted or requeued."""
        worker, _client, _token = make_worker_client('enabled-again')
        real = worker_admin._disable_and_take_back

        def disable_then_enable(pk, admin, message):
            row = real(pk, admin, message)
            Worker.objects.filter(pk=pk).update(disabled_at=None, disabled_by=None)
            return row
        monkeypatch.setattr(worker_admin, '_disable_and_take_back', disable_then_enable)

        response = admin_client.delete(f'{HEARTBEAT_URL}{worker.uuid}/')

        assert response.status_code == 409
        assert response.json() == {'detail': 'This worker was enabled again; try Remove again.'}
        assert Worker.objects.filter(pk=worker.pk).exists()
        assert Token.objects.filter(user_id=worker.user_id).exists()

    def test_the_worker_is_locked_before_any_requeue(self, make_worker_client, asset, monkeypatch):
        """WM-ADM-4 (D15): Job rows, then the Worker row, then the requeue."""
        worker, _client, _token = make_worker_client('lock-order')
        Job.objects.create(
            name='Run', asset=asset, output_file_pattern='//r/#.png', status=JobStatus.RENDERING,
            assigned_worker=worker,
        )
        events = []
        real_lock = worker_admin.lock_own_rows

        def lock(queryset, *args, **kwargs):
            events.append(queryset.model.__name__)
            return real_lock(queryset, *args, **kwargs)
        monkeypatch.setattr(worker_admin, 'lock_own_rows', lock)
        monkeypatch.setattr(
            worker_admin, 'requeue_uncounted',
            lambda job, message: events.append('requeue') or requeue_uncounted(job, message),
        )
        Worker.objects.filter(pk=worker.pk).update(disabled_at=worker.first_seen)

        worker_admin._remove_in_transaction(worker.pk)

        assert events == ['Job', 'Worker', 'requeue']


class TestHeartbeatOfARemovedWorker:
    def test_a_deleted_token_without_a_worker_is_401_not_403(self):
        """WM-GATE-4: Remove deleted the token and the row while the request was in flight."""
        request = SimpleNamespace(auth=Token(key='gone' * 10), user=SimpleNamespace(pk=None), data={})

        worker, error = bind_heartbeat_caller(request, None)

        assert worker is None
        assert error.status_code == 401
        assert error['WWW-Authenticate'] == 'Token'

    def test_a_token_that_still_exists_without_a_worker_is_403(self, admin_user):
        """WM-GATE-4: a token left without its worker is 403."""
        token = Token.objects.create(user=admin_user)
        request = SimpleNamespace(auth=token, user=SimpleNamespace(pk=admin_user.pk), data={})

        _worker, error = bind_heartbeat_caller(request, None)

        assert error.status_code == 403


class TestWorkerSaveNameFill:
    def test_no_free_name_raises_instead_of_storing_an_empty_name(self, monkeypatch):
        """WM-NM-4: an empty name never reaches the table."""
        monkeypatch.setattr(worker_names, 'free_name', lambda base, queryset: None)

        with pytest.raises(ValueError):
            Worker.objects.create(hostname='nameless')

        assert Worker.objects.count() == 0

    def test_a_save_of_the_name_writes_its_key(self, make_worker_client):
        """WM-NM-3: ``update_fields`` with ``name`` also writes ``name_key``."""
        worker, _client, _token = make_worker_client('keyed')
        worker.name = 'Renamed Box'

        worker.save(update_fields=['name'])

        assert Worker.objects.values_list('name_key', flat=True).get(pk=worker.pk) == 'renamed box'

    def test_the_admin_cannot_add_a_worker(self, rf, admin_user):
        """WM-NM-4: the Django admin cannot add a worker."""
        request = rf.get('/')
        request.user = admin_user

        assert site._registry[Worker].has_add_permission(request) is False


class TestRenamedAlertMessage:
    def test_a_second_rename_reads_from_the_first_previous_name(self, make_worker_client):
        """WM-AL-1: "<first name> renamed itself to <newest>", not the intermediate name."""
        worker, client, _token = make_worker_client('first-name')

        for seq, name in ((1, 'Second'), (2, 'Third')):
            body = {'hostname': 'first-name', 'name_request': {'seq': seq, 'name': name}}
            assert client.post(HEARTBEAT_URL, body, format='json').status_code == 200

        [alert] = Notification.objects.all()
        assert (alert.previous_name, alert.worker_name) == ('first-name', 'Third')
        assert alert.message == 'first-name renamed itself to Third'


@pytest.mark.django_db(transaction=True)
def test_requeue_uncounted_outside_a_transaction_is_refused():
    """WM-ADM-3: like ``requeue_or_fail``, it needs the caller's atomic block."""
    with pytest.raises(RuntimeError, match='requeue_uncounted'):
        requeue_uncounted(Job(), 'message')


class TestParsedIp:
    def test_an_ipv6_zone_is_not_an_address(self):
        """WM-ST-1: ``fe80::1%eth0`` stores nothing."""
        assert parsed_ip('fe80::1%eth0') is None

    def test_plain_addresses_still_parse(self):
        """WM-ST-1: plain addresses still parse after the IPv6 zone rule."""
        assert parsed_ip(' 10.0.0.5 ') == '10.0.0.5'
        assert parsed_ip('FE80::1') == 'fe80::1'


class TestUuidPathParameter:
    def test_the_detail_routes_type_uuid(self):
        """WM-ADM-1: ``uuid`` is a path parameter of format uuid on the detail and action routes."""
        schema = json.loads(Client().get('/api/schema/?format=json', HTTP_ACCEPT='application/json').content)

        for path, method in (('/api/heartbeat/{uuid}/', 'delete'), ('/api/heartbeat/{uuid}/accept/', 'post')):
            [parameter] = [p for p in schema['paths'][path][method]['parameters'] if p['name'] == 'uuid']
            assert parameter['in'] == 'path'
            assert parameter['schema'] == {'type': 'string', 'format': 'uuid'}


class TestPendingWorkerPlatformIsNotWanted:
    def test_only_an_accepted_workers_platform_is_wanted(self):
        """WM-ENR-2: a worker waiting for approval makes the cache fetch nothing for its platform."""
        SupportedBlenderVersion.objects.update_or_create(
            series='4.5', defaults={'major': 4, 'minor': 5, 'resolved_version': '4.5.3'},
        )
        worker = Worker.objects.create(hostname='pending-box', blender_platform='linux-x64', approval='pending')

        assert wanted.is_wanted('4.5.3', 'linux-x64') is False

        Worker.objects.filter(pk=worker.pk).update(approval='accepted')
        assert wanted.is_wanted('4.5.3', 'linux-x64') is True
