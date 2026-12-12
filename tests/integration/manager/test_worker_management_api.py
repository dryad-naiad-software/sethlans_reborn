# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker management: the worker as the API shows it (WM-ST-5), the
shown-status precedence, the OpenAPI names (WM-ST-5, WM-NM-1, WM-NM-9),
``assigned_worker_name`` on jobs and the ``WorkerAdmin`` rules (WM-ST-2).
"""

from datetime import timedelta

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from workers.constants import WORKER_STALENESS_SECONDS
from workers.models import Job, Worker
from workers.serializers import WorkerSerializer
from workers.serializers.workers import WorkerAnswerSerializer

from .token_admin_helpers import HEARTBEAT_URL

User = get_user_model()
pytestmark = pytest.mark.django_db
STALE = timedelta(seconds=WORKER_STALENESS_SECONDS + 30)
NEVER_SERIALIZED = {'machine_id_hash', 'name_key', 'name_request_seq', 'first_ip', 'boot_id', 'card_choice_issued'}
NEW_FIELDS = {'uuid', 'name', 'approval', 'accepted_at', 'accepted_by', 'disabled', 'disabled_at', 'disabled_by',
              'offline_since', 'hold', 'first_seen', 'enroll_ip'}


def _worker(hostname='shown', **fields):
    """An accepted, fresh, idle worker with ``fields`` applied."""
    worker = Worker.objects.create(hostname=hostname, approval='accepted', status='IDLE')
    if fields:
        Worker.objects.filter(pk=worker.pk).update(**fields)
        worker.refresh_from_db()
    return worker


def _status(worker):
    return WorkerSerializer(worker).data['status']


class TestShownStatus:
    """WM-ST-5: PENDING, DISABLED, OFFLINE, hold, RENDERING, IDLE; the first match wins."""

    def test_idle_and_rendering(self):
        assert _status(_worker('a')) == 'IDLE'
        assert _status(_worker('b', status='RENDERING')) == 'RENDERING'

    def test_pending_comes_first(self):
        worker = _worker('p', approval='pending', disabled_at=timezone.now(), hold='paused',
                         last_seen=timezone.now() - STALE)
        assert _status(worker) == 'PENDING'

    def test_disabled_beats_offline_and_hold(self):
        worker = _worker('d', disabled_at=timezone.now(), hold='paused', last_seen=timezone.now() - STALE)
        assert _status(worker) == 'DISABLED'

    def test_offline_comes_from_a_stale_last_seen_not_offline_since(self):
        """WM-ST-5: ``offline_since`` set but a fresh heartbeat is not OFFLINE; a stale ``last_seen`` is."""
        assert _status(_worker('s1', offline_since=timezone.now())) == 'IDLE'
        stale = _worker('s2', last_seen=timezone.now() - STALE, hold='paused')
        assert _status(stale) == 'OFFLINE'

    @pytest.mark.parametrize('hold, shown', [
        ('paused', 'PAUSED'), ('outside_hours', 'OUTSIDE_HOURS'), ('in_use', 'IN_USE')])
    def test_hold_beats_rendering_and_idle(self, hold, shown):
        assert _status(_worker(f'h-{hold}', hold=hold, status='RENDERING')) == shown

    def test_a_row_that_never_reported_keeps_its_stored_offline(self):
        """The model default is OFFLINE until the first heartbeat; it stays what it was."""
        assert _status(_worker('n', status='OFFLINE')) == 'OFFLINE'

    def test_the_context_clock_is_used(self):
        worker = _worker('clock')
        later = {'now': timezone.now() + STALE}
        assert WorkerSerializer(worker, context=later).data['status'] == 'OFFLINE'


class TestWorkerPayload:
    """WM-ST-5: the new fields, the ones never serialized, and the pending ``ui_url``."""

    def test_new_fields_are_present_and_secrets_are_not(self):
        data = WorkerSerializer(_worker('payload')).data
        assert NEW_FIELDS <= set(data)
        assert not NEVER_SERIALIZED & set(data)

    def test_values(self):
        admin_user = User.objects.create_user('acceptor')
        now = timezone.now()
        worker = _worker('values', accepted_at=now, accepted_by=admin_user, disabled_at=now, disabled_by=admin_user,
                         hold='in_use', enroll_ip='10.1.2.3', first_ip='10.1.2.3', name_request_seq=4)
        data = WorkerSerializer(worker).data
        assert data['uuid'] == str(worker.uuid)
        assert (data['name'], data['hostname'], data['approval'], data['hold']) == (
            'values', 'values', 'accepted', 'in_use')
        assert (data['accepted_by'], data['disabled_by'], data['disabled']) == ('acceptor', 'acceptor', True)
        assert data['enroll_ip'] == '10.1.2.3'
        assert 'first_ip' not in data and 'name_request_seq' not in data

    def test_disabled_is_false_without_a_disabled_at(self):
        data = WorkerSerializer(_worker('on')).data
        assert (data['disabled'], data['disabled_at'], data['accepted_by']) == (False, None, None)

    def test_the_new_fields_are_read_only(self):
        serializer = WorkerSerializer()
        for name in ('uuid', 'name', 'hostname', 'approval', 'hold', 'accepted_by', 'disabled', 'disabled_by',
                     'accepted_at', 'disabled_at', 'offline_since', 'first_seen', 'enroll_ip', 'status'):
            assert serializer.fields[name].read_only, name

    def test_a_pending_row_shows_no_ui_url(self):
        pending = Worker.objects.create(hostname='pend', ui_url='https://10.0.0.5:8081/')
        accepted = _worker('acc', ui_url='https://10.0.0.6:8081/')
        assert WorkerSerializer(pending).data['ui_url'] is None
        assert WorkerSerializer(accepted).data['ui_url'] == 'https://10.0.0.6:8081/'

    def test_the_answer_serializer_leaves_out_the_usernames(self):
        data = WorkerAnswerSerializer(_worker('answer')).data
        assert NEW_FIELDS - {'accepted_by', 'disabled_by'} <= set(data)
        assert not {'accepted_by', 'disabled_by'} & set(data)
        assert not NEVER_SERIALIZED & set(data)

    def test_the_list_needs_no_query_per_worker(self, admin_client):
        """WM-ST-5: ``accepted_by`` and ``disabled_by`` are joined once for the whole list."""
        user = User.objects.create_user('listed-by')
        admin_client.get(HEARTBEAT_URL)  # the first request makes one-off queries
        for n in range(2):
            _worker(f'few{n}', accepted_by=user, disabled_by=user)
        with CaptureQueriesContext(connection) as few:
            assert len(admin_client.get(HEARTBEAT_URL).data) == 2
        for n in range(5):
            _worker(f'more{n}', accepted_by=user, disabled_by=user)
        with CaptureQueriesContext(connection) as many:
            assert len(admin_client.get(HEARTBEAT_URL).data) == 7
        assert len(many) == len(few)

    def test_list_is_ordered_by_name(self, admin_client):
        _worker('zz-host', name='Banana', name_key='banana')
        _worker('aa-host', name='apple', name_key='apple')
        assert [row['name'] for row in admin_client.get(HEARTBEAT_URL).data] == ['apple', 'Banana']


class TestHeartbeatAnswer:

    def test_the_answer_carries_the_identity_and_state_fields(self, make_worker_client, default_version):
        """WM-GATE-4: the heartbeat answer carries the identity and state fields."""
        worker, client, _token = make_worker_client('answer-host')
        resp = client.post(HEARTBEAT_URL, {'hostname': 'answer-host'}, format='json')
        assert resp.status_code == 200
        assert resp.data['uuid'] == str(worker.uuid)
        assert (resp.data['name'], resp.data['approval'], resp.data['disabled']) == ('answer-host', 'accepted', False)
        assert not {'accepted_by', 'disabled_by'} & set(resp.data)
        assert not NEVER_SERIALIZED & set(resp.data)

    def test_a_pending_worker_answer_has_no_ui_url(self, make_worker_client, default_version):
        """WM-GATE-4: a pending worker answer has no ui_url."""
        worker, client, _token = make_worker_client('pending-answer')
        Worker.objects.filter(pk=worker.pk).update(approval='pending')
        resp = client.post(HEARTBEAT_URL, {'hostname': 'pending-answer', 'ui_url': 'https://10.0.0.7:8081/'},
                           format='json')
        assert resp.status_code == 200
        assert resp.data['approval'] == 'pending'
        assert resp.data['ui_url'] is None
        assert resp.data['status'] == 'PENDING'


@pytest.fixture(scope='module')
def schema(django_db_blocker):
    with django_db_blocker.unblock():
        resp = Client().get('/api/schema/?format=json', HTTP_ACCEPT='application/json')
    assert resp.status_code == 200
    import json
    return json.loads(resp.content.decode('utf-8'))


class TestSchema:
    """WM-ST-5, WM-NM-1, WM-NM-9: the OpenAPI names."""

    def test_the_enums_are_pinned_to_their_choices(self, schema):
        comps = schema['components']['schemas']
        assert comps['WorkerStatusEnum']['enum'] == [
            'PENDING', 'DISABLED', 'OFFLINE', 'PAUSED', 'OUTSIDE_HOURS', 'IN_USE', 'RENDERING', 'IDLE']
        assert comps['WorkerApprovalEnum']['enum'] == ['pending', 'accepted']
        assert comps['WorkerHoldEnum']['enum'] == ['paused', 'outside_hours', 'in_use']
        assert comps['WorkerNameRequestResultEnum']['enum'] == ['applied', 'stale', 'taken', 'invalid']

    def test_worker_status_uses_the_pinned_enum(self, schema):
        props = schema['components']['schemas']['WorkerHeartbeatResponse']['properties']
        assert props['status']['allOf'][0]['$ref'].endswith('/WorkerStatusEnum')
        assert props['approval']['allOf'][0]['$ref'].endswith('/WorkerApprovalEnum')
        assert props['status']['readOnly'] is True

    def test_new_fields_are_read_only_and_secrets_absent(self, schema):
        props = schema['components']['schemas']['WorkerHeartbeatResponse']['properties']
        for name in ('uuid', 'name', 'hostname', 'disabled', 'disabled_at', 'first_seen', 'enroll_ip',
                     'offline_since', 'accepted_at'):
            assert props[name]['readOnly'] is True, name
        assert not NEVER_SERIALIZED & set(props)

    def test_the_result_field_is_on_the_heartbeat_answer(self, schema):
        answer = schema['components']['schemas']['WorkerHeartbeatResponse']['properties']
        assert 'name_request_result' in answer
        assert not {'accepted_by', 'disabled_by'} & set(answer)
        result = schema['components']['schemas']['WorkerNameRequestResult']
        assert result['properties']['result']['$ref'].endswith('/WorkerNameRequestResultEnum')

    def test_detail_routes_take_the_uuid_and_regenerate_is_gone(self, schema):
        paths = schema['paths']
        assert '/api/heartbeat/{uuid}/revoke_token/' in paths
        assert '/api/heartbeat/{uuid}/force_reenroll/' in paths
        assert '/api/heartbeat/{uuid}/yield-event/' in paths
        assert not [path for path in paths if 'regenerate_token' in path]
        assert not [path for path in paths if path.startswith('/api/heartbeat/{id}')]

    def test_job_has_the_worker_name(self, schema):
        props = schema['components']['schemas']['Job']['properties']
        assert props['assigned_worker_name']['readOnly'] is True


class TestJobWorkerName:
    """WM-NM-9: ``assigned_worker_name`` on jobs, with no query per job."""

    @staticmethod
    def _jobs(asset, count):
        for n in range(count):
            worker = _worker(f'job-host-{asset.pk}-{count}-{n}', name=f'Node {count}-{n}',
                             name_key=f'node {count}-{n}')
            Job.objects.create(name=f'J{count}-{n}', asset=asset, output_file_pattern='//r/f.png',
                               start_frame=1, end_frame=1, assigned_worker=worker, status='RENDERING')

    def test_the_name_is_shown(self, admin_client, asset):
        self._jobs(asset, 1)
        data = admin_client.get('/api/jobs/').data
        [row] = data['results'] if isinstance(data, dict) else data
        assert row['assigned_worker_name'] == 'Node 1-0'
        assert row['assigned_worker_hostname'].startswith('job-host-')

    def test_listing_does_not_query_the_worker_per_job(self, admin_client, asset):
        self._jobs(asset, 2)
        with CaptureQueriesContext(connection) as few:
            assert admin_client.get('/api/jobs/').status_code == 200
        self._jobs(asset, 6)
        with CaptureQueriesContext(connection) as many:
            assert admin_client.get('/api/jobs/').status_code == 200
        assert len(many) == len(few)


class TestWorkerAdmin:
    """WM-ST-2, WM-NM-9: the admin edits no state field and offers no delete."""

    @pytest.fixture
    def model_admin(self):
        return admin.site._registry[Worker]

    def test_state_and_identity_fields_are_read_only(self, model_admin):
        expected = {'user', 'uuid', 'name', 'name_key', 'name_request_seq', 'approval', 'accepted_at', 'accepted_by',
                    'disabled_at', 'disabled_by', 'offline_since', 'machine_id_hash', 'enroll_ip', 'first_ip',
                    'hold', 'first_seen', 'card_status', 'card_alert_dismissals', 'card_choice_request',
                    'card_choice_issued', 'card_choice_outcome'}
        assert expected <= set(model_admin.readonly_fields)

    def test_list_search_and_ordering_use_the_name(self, model_admin):
        assert model_admin.list_display[0] == 'name'
        assert 'name' in model_admin.search_fields and 'hostname' in model_admin.search_fields
        assert model_admin.ordering == ('name_key',)

    def test_no_delete_action(self, model_admin, rf, admin_user):
        request = rf.get('/admin/workers/worker/')
        request.user = admin_user
        assert 'delete_selected' not in model_admin.get_actions(request)
        assert model_admin.has_delete_permission(request) is False
        assert model_admin.has_delete_permission(request, _worker('adm')) is False

    def test_no_state_field_is_left_editable(self, model_admin):
        """Every state, identity and name field is either not editable or read-only in the admin."""
        editable = {f.name for f in Worker._meta.fields if f.editable} - set(model_admin.readonly_fields)
        assert not editable & {'approval', 'uuid', 'name', 'name_key', 'machine_id_hash', 'disabled_at', 'hold',
                               'accepted_at', 'offline_since', 'first_seen', 'first_ip', 'enroll_ip', 'user'}
