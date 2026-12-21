# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests for the card-choice fields' migration, serializer and
OpenAPI shapes (worker card selection FR-CM-9, FR-CM-14, FR-CR-4,
AC-35).
"""

import json

import pytest
from django.db import connection
from django.test import Client

from workers.models import Worker
from workers.serializers import WorkerSerializer
from workers.views.heartbeat_schema import WorkerHeartbeatResponseSerializer

from .migration_helpers import migrate_to, migrate_to_latest

BEFORE = [('workers', '0024_worker_card_status')]
AFTER = [('workers', '0025_worker_card_choice')]
CHOICE_COLUMNS = {'card_choice_request', 'card_choice_issued', 'card_choice_outcome'}


def _columns():
    with connection.cursor() as cursor:
        return {c.name for c in connection.introspection.get_table_description(cursor, 'workers_worker')}


@pytest.fixture
def at_0024(transactional_db):
    try:
        yield migrate_to(BEFORE)
    finally:
        migrate_to_latest()


@pytest.mark.django_db(transaction=True)
class TestMigration:

    def test_existing_rows_get_empty_values_and_reverse_drops_the_columns(self, at_0024):
        at_0024.get_model('workers', 'Worker').objects.create(hostname='old-row', card_status={'schema': 1})
        apps = migrate_to(AFTER)
        found = apps.get_model('workers', 'Worker').objects.get(hostname='old-row')
        assert (found.card_choice_request, found.card_choice_issued, found.card_choice_outcome) == ({}, [], {})
        assert found.card_status == {'schema': 1}
        migrate_to(BEFORE)
        assert not CHOICE_COLUMNS & _columns()


@pytest.mark.django_db
class TestSerializer:

    def test_help_texts(self):
        def text(name):
            return Worker._meta.get_field(name).help_text
        assert 'card-choice action' in text('card_choice_request')
        assert 'card-choice action' in text('card_choice_issued')
        assert 'Not exposed' in text('card_choice_issued')
        assert 'not verified' in text('card_choice_outcome')

    @pytest.mark.parametrize('value', [{}, None])
    def test_empty_values_are_null(self, value):
        data = WorkerSerializer(Worker(hostname='s', card_status=value, card_choice_request=value,
                                       card_choice_outcome=value)).data
        assert (data['card_status'], data['card_choice_request'], data['card_choice_outcome']) == (None, None, None)

    def test_values_are_shown_and_read_only_and_the_issued_list_is_not(self):
        worker = Worker(hostname='s', card_choice_request={'id': 'a' * 32}, card_choice_outcome={'id': 'b' * 32},
                        card_choice_issued=[{'id': 'a' * 32}])
        data = WorkerSerializer(worker).data
        assert data['card_choice_request'] == {'id': 'a' * 32}
        assert data['card_choice_outcome'] == {'id': 'b' * 32}
        assert 'card_choice_issued' not in data
        fields = WorkerSerializer().fields
        assert fields['card_choice_request'].read_only and fields['card_choice_outcome'].read_only
        assert 'card_choice_issued' not in WorkerHeartbeatResponseSerializer().fields


@pytest.mark.django_db
class TestOpenAPI:

    @pytest.fixture
    def schema(self):
        resp = Client().get('/api/schema/?format=json', HTTP_ACCEPT='application/json')
        assert resp.status_code == 200
        return json.loads(resp.content.decode('utf-8'))

    def test_worker_fields_are_nullable_with_optional_inner_fields(self, schema):
        comps = schema['components']['schemas']
        props = comps['WorkerHeartbeatResponse']['properties']
        assert 'card_choice_issued' not in props
        for name in ('card_choice_request', 'card_choice_outcome'):
            assert props[name]['nullable'] is True and props[name]['readOnly'] is True, name
        for name in ('WorkerCardChoiceRequest', 'WorkerCardChoiceOutcome', 'WorkerCardChoiceCard'):
            assert 'required' not in comps[name], name
        assert 'FR-CM-12' in comps['WorkerHeartbeatResponse']['properties']['card_choice_request']['description']

    def test_outcome_enums_are_pinned(self, schema):
        comps = schema['components']['schemas']
        assert comps['WorkerCardOutcomeResultEnum']['enum'] == ['applied', 'refused']
        assert 'stale_revision' in comps['WorkerCardOutcomeCodeEnum']['enum']

    def test_card_choice_action_is_documented(self, schema):
        path = schema['paths']['/api/heartbeat/{uuid}/card-choice/']
        assert set(path['post']['responses']) == {'202', '400', '401', '403', '404', '409', '411', '413', '415'}
        assert set(path['delete']['responses']) == {'204', '401', '403', '404', '409'}
        assert 'requestBody' not in path['delete']
        content = path['post']['requestBody']['content']
        assert set(content) == {'application/json'}
        assert content['application/json']['schema']['$ref'].endswith('/CardChoiceBody')
        comps = schema['components']['schemas']
        assert set(comps['CardChoiceBody']['required']) == {'method', 'gpu_mode', 'cards', 'shown', 'base_revision'}
        sent = path['post']['responses']['202']['content']['application/json']['schema']['$ref']
        assert sent.endswith('/CardChoiceSendResponse')
        request = comps['CardChoiceSendResponse']['properties']['card_choice_request']
        assert request == {'$ref': '#/components/schemas/CardChoiceSentRequest'}
        assert set(comps['CardChoiceSentRequest']['required']) == {
            'method', 'gpu_mode', 'cards', 'shown', 'base_revision', 'id', 'requested_by', 'requested_at'}
        assert comps['CardChoiceSendResponse']['properties']['replaced']['nullable'] is True
