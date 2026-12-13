# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker management: the OpenAPI shape of the admin actions
(WM-ADM-1), the enrollment answer (WM-ENR-2) and the worker answer's new keys.
"""

import json

import pytest
from django.test import Client

DETAIL = '/api/heartbeat/{uuid}/'


@pytest.fixture(scope='module')
def schema(django_db_blocker):
    with django_db_blocker.unblock():
        resp = Client().get('/api/schema/?format=json', HTTP_ACCEPT='application/json')
    assert resp.status_code == 200
    return json.loads(resp.content.decode('utf-8'))


def _operation(schema, path, method):
    return schema['paths'][path][method]


class TestActions:
    @pytest.mark.parametrize('action', ['disable', 'enable'])
    def test_bodyless_actions_answer_the_worker(self, schema, action):
        """WM-ADM-1: ``request=None`` and 200 ``Worker`` (the answer is the row)."""
        operation = _operation(schema, f'{DETAIL}{action}/', 'post')

        assert 'requestBody' not in operation
        assert operation['responses']['200']['content']['application/json']['schema']['$ref'].endswith('/Worker')
        assert {'401', '403', '404'} <= set(operation['responses'])

    def test_accept_takes_a_json_verify_code_and_documents_400_and_409(self, schema):
        """WM-ADM-1, WM-ID-5: Accept carries the verify code; 400 and 409 are documented."""
        operation = _operation(schema, f'{DETAIL}accept/', 'post')

        assert list(operation['requestBody']['content']) == ['application/json']
        assert operation['responses']['200']['content']['application/json']['schema']['$ref'].endswith('/Worker')
        assert {'200', '400', '401', '403', '404', '409'} <= set(operation['responses'])

    def test_rename_takes_a_json_name_and_documents_400_and_409(self, schema):
        """WM-ADM-1: rename takes a JSON name and documents 400 and 409."""
        operation = _operation(schema, f'{DETAIL}rename/', 'post')

        assert list(operation['requestBody']['content']) == ['application/json']
        assert {'200', '400', '401', '403', '404', '409'} <= set(operation['responses'])

    def test_remove_is_a_204_delete_on_the_detail_route(self, schema):
        """WM-ADM-1: Remove is a 204 DELETE on the detail route."""
        operation = _operation(schema, DETAIL, 'delete')

        assert '204' in operation['responses']
        assert {'401', '403', '404'} <= set(operation['responses'])

    def test_the_worker_has_the_new_keys_and_no_is_active(self, schema):
        """WM-ST-5: the worker schema has the new keys and no is_active."""
        props = schema['components']['schemas']['Worker']['properties']

        assert {'uuid', 'name', 'approval', 'disabled', 'hold', 'verify_code', 'enroll_ip'} <= set(props)
        assert 'is_active' not in props
        assert 'name_request_result' not in props  # only on the heartbeat answer (WM-ST-5)


class TestWorkerNullability:
    """WM-ST-5: the schema says which new fields can be null and what type they are."""

    NULLABLE = ['accepted_by', 'disabled_by', 'accepted_at', 'disabled_at', 'offline_since',
                'hold', 'enroll_ip', 'verify_code']

    @pytest.mark.parametrize('name', NULLABLE)
    def test_fields_that_can_be_null_are_nullable(self, schema, name):
        """WM-ST-5: fields that can be null are nullable in the schema."""
        props = schema['components']['schemas']['Worker']['properties']

        assert props[name].get('nullable') is True

    @pytest.mark.parametrize('name', ['accepted_by', 'disabled_by', 'enroll_ip', 'verify_code'])
    def test_nullable_text_fields_are_strings(self, schema, name):
        """WM-ST-5: nullable text fields are strings in the schema."""
        assert schema['components']['schemas']['Worker']['properties'][name]['type'] == 'string'

    @pytest.mark.parametrize('name', ['accepted_at', 'disabled_at', 'offline_since', 'first_seen'])
    def test_timestamps_are_date_times(self, schema, name):
        """WM-ST-5: timestamps are date-times in the schema."""
        prop = schema['components']['schemas']['Worker']['properties'][name]

        assert (prop['type'], prop['format']) == ('string', 'date-time')

    def test_first_seen_is_never_null(self, schema):
        """WM-ST-1: first_seen is never null in the schema."""
        assert 'nullable' not in schema['components']['schemas']['Worker']['properties']['first_seen']

    @pytest.mark.parametrize('name', ['has_token', 'disabled'])
    def test_flags_are_booleans(self, schema, name):
        """WM-ST-5: flags are booleans in the schema."""
        assert schema['components']['schemas']['Worker']['properties'][name]['type'] == 'boolean'


class TestEnrollmentAnswer:
    def test_the_signed_payload_documents_status_worker_uuid_and_name(self, schema):
        """WM-ENR-2: the signed enrollment payload documents status, worker_uuid and name."""
        payload = schema['components']['schemas']['EnrollmentPayload']

        assert {'status', 'worker_uuid', 'name'} <= set(payload['properties'])
        assert {'status', 'worker_uuid', 'name'} <= set(payload['required'])

    def test_enrollment_documents_the_409(self, schema):
        """WM-ENR-1: enrollment documents the 409."""
        assert '409' in _operation(schema, '/api/enroll/', 'post')['responses']
