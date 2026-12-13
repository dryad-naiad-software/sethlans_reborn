# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker management: what enrollment writes and answers (WM-ENR-2,
WM-NM-4, WM-NM-2, WM-ST-1, WM-ST-3).

A new row starts ``pending`` with its own uuid, a name from its hostname
(suffixed when taken, found inside the savepoint that also holds the user),
a ``worker_<uuid hex>`` user and the parsed source addresses; the signed
answer carries ``status``, ``worker_uuid`` and ``name``.  Matching by machine
id and the proof changes come later (WM-ID-3).
"""

import re
from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError
from rest_framework.test import APIClient

from workers.models import Worker
from workers.services import worker_rows
from workers.services.auto_enroll import auto_enroll_local_worker

from .conftest import enroll_body, reply_token

User = get_user_model()
ENROLL_URL = '/api/enroll/'
pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _enroll_env(seeded_enrollment_key, ready_runtime_state, reset_enroll_module_state, default_version):
    """Everything ``POST /api/enroll/`` needs."""


def _enroll(hostname, **extra):
    response = APIClient().post(ENROLL_URL, enroll_body(hostname=hostname), format='json', **extra)
    return response


class TestNewRow:
    def test_a_new_row_is_pending_and_the_signed_answer_says_so(self):
        """WM-ENR-2: ``status``, ``worker_uuid`` and ``name`` are in the signed payload."""
        response = _enroll('fresh-host')

        assert response.status_code == 200
        payload = response.json()['payload']
        worker = Worker.objects.get(hostname='fresh-host')
        assert worker.approval == 'pending'
        assert (payload['status'], payload['worker_uuid'], payload['name']) == (
            'pending', str(worker.uuid), 'fresh-host')
        assert worker.accepted_at is None

    def test_the_user_is_named_after_the_uuid_and_is_a_plain_worker_user(self):
        """WM-NM-2: ``worker_<uuid hex>``, not staff, no usable password."""
        _enroll('user-host')

        worker = Worker.objects.get(hostname='user-host')
        assert worker.user.username == f'worker_{worker.uuid.hex}'
        assert not worker.user.is_staff and not worker.user.has_usable_password()

    def test_is_active_is_not_written(self):
        """WM-ST-3: enrollment leaves the retired column at its default."""
        _enroll('column-host')
        Worker.objects.filter(hostname='column-host').update(is_active=False)

        _enroll('column-host')

        assert Worker.objects.get(hostname='column-host').is_active is False

    def test_the_source_address_is_parsed_and_first_ip_is_never_rewritten(self):
        """WM-ST-1: ``enroll_ip`` and ``first_ip`` at creation; only ``enroll_ip`` follows a re-enrollment."""
        _enroll('addr-host', HTTP_X_FORWARDED_FOR='203.0.113.7')
        worker = Worker.objects.get(hostname='addr-host')
        assert (worker.enroll_ip, worker.first_ip) == ('203.0.113.7', '203.0.113.7')

        _enroll('addr-host', HTTP_X_FORWARDED_FOR='198.51.100.9')

        worker.refresh_from_db()
        assert (worker.enroll_ip, worker.first_ip) == ('198.51.100.9', '203.0.113.7')

    def test_an_address_that_does_not_parse_is_stored_null(self):
        """WM-ST-1: null, never the raw text."""
        _enroll('junk-host', HTTP_X_FORWARDED_FOR='not an address')

        worker = Worker.objects.get(hostname='junk-host')
        assert (worker.enroll_ip, worker.first_ip) == (None, None)

    def test_a_re_enrollment_keeps_the_row_its_approval_and_its_name(self):
        """Until machine-id matching (WM-ID-3), the hostname lookup gives the same row, approval, name and a new token."""
        first = reply_token(_enroll('keep-host').json())
        Worker.objects.filter(hostname='keep-host').update(approval='accepted', name='Kept', name_key='kept')

        second = _enroll('keep-host')

        assert second.status_code == 200
        assert reply_token(second.json()) != first
        worker = Worker.objects.get(hostname='keep-host')
        assert (worker.approval, worker.name, second.json()['payload']['status']) == ('accepted', 'Kept', 'accepted')
        assert second.json()['payload']['name'] == 'Kept'
        assert Worker.objects.filter(hostname='keep-host').count() == 1


class TestName:
    def test_a_taken_name_gets_the_next_suffix(self):
        """WM-NM-4: a second computer whose name is taken joins as "<name> (2)"."""
        Worker.objects.create(hostname='elsewhere', name='studio', approval='accepted')

        payload = _enroll('studio').json()['payload']

        assert payload['name'] == 'studio (2)'
        assert Worker.objects.get(hostname='studio').name == 'studio (2)'

    def test_the_comparison_ignores_case(self):
        """WM-NM-2: the taken-name comparison ignores case."""
        Worker.objects.create(hostname='elsewhere', name='Studio', approval='accepted')

        assert _enroll('STUDIO').json()['payload']['name'] == 'STUDIO (2)'

    def test_no_free_name_is_409_and_leaves_no_user(self):
        """WM-NM-4: "Choose another name for this worker."; no worker and no user."""
        users = User.objects.count()
        with mock.patch.object(worker_rows, 'free_name', return_value=None):
            response = _enroll('full-host')

        assert response.status_code == 409
        assert response.json() == {'detail': 'Choose another name for this worker.'}
        assert not Worker.objects.filter(hostname='full-host').exists()
        assert User.objects.count() == users

    def test_a_name_key_race_retries_with_the_next_suffix_and_leaves_no_orphan_user(self):
        """WM-NM-4: the insert loses on ``name_key``; the savepoint rolls the user back, the retry succeeds."""
        Worker.objects.create(hostname='winner', name='race', approval='accepted')
        real = worker_rows.free_name
        offers = iter(['race', None])

        def stale_then_real(base, queryset):
            stale = next(offers)
            return stale if stale else real(base, queryset)

        users = User.objects.count()
        with mock.patch.object(worker_rows, 'free_name', stale_then_real):
            response = _enroll('race')

        assert response.status_code == 200
        assert response.json()['payload']['name'] == 'race (2)'
        assert User.objects.count() == users + 1

    def test_an_insert_error_that_is_not_the_name_leaves_no_user(self):
        """WM-NM-4: the cause is found by re-querying; another cause is raised (500), with no user left."""
        users = User.objects.count()
        with mock.patch.object(Worker.objects, 'create', side_effect=IntegrityError('other')):
            response = _enroll('broken-host')

        assert response.status_code == 500
        assert User.objects.count() == users

    def test_a_name_is_made_from_a_hostname_that_is_only_dots(self):
        """WM-NM-4: a hostname of only dots still gives a valid name."""
        assert _enroll('...').json()['payload']['name'] == 'worker'


class TestAutoEnroll:
    def test_the_local_worker_is_accepted_when_the_row_is_created(self):
        """WM-ENR-3: accepted at once, by nobody, with a uuid-named user."""
        auto_enroll_local_worker(hostname='local-box')

        worker = Worker.objects.get(hostname='local-box')
        assert (worker.approval, worker.accepted_by, worker.accepted_at is not None) == ('accepted', None, True)
        assert re.fullmatch(r'worker_[0-9a-f]{32}', worker.user.username)

    def test_an_existing_pending_row_is_never_upgraded(self):
        """WM-ENR-3: auto-enroll accepts only a row it creates."""
        Worker.objects.create(hostname='local-box', approval='pending')

        auto_enroll_local_worker(hostname='local-box')

        assert Worker.objects.get(hostname='local-box').approval == 'pending'

    def test_a_row_without_a_user_gets_a_new_one(self):
        """WM-ENR-3: a matched row whose user is null is relinked under the row lock."""
        worker = Worker.objects.create(hostname='local-box', approval='accepted')

        auto_enroll_local_worker(hostname='local-box')

        worker.refresh_from_db()
        assert worker.user is not None and worker.user.username == f'worker_{worker.uuid.hex}'
