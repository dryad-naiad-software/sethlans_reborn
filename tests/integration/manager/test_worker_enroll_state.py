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
id is tested in ``test_enroll_matching.py`` (WM-ID-3).
"""

import re
from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError
from rest_framework.test import APIClient

from tests.unit.manager._enroll_body import machine_id_for
from workers.models import Worker
from workers.services import auto_enroll, worker_matching, worker_rows
from workers.services.auto_enroll import auto_enroll_local_worker
from workers.services.machine_ids import hash_machine_id

from .conftest import reply_token
from .enroll_helpers import enroll_body

User = get_user_model()
ENROLL_URL = '/api/enroll/'
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('behind_caddy')]


@pytest.fixture(autouse=True)
def _enroll_env(seeded_enrollment_key, ready_runtime_state, reset_enroll_module_state, default_version):
    """Everything ``POST /api/enroll/`` needs."""


def _enroll(hostname, token=None, **http):
    """Enroll *hostname*; a machine that holds *token* sends its token proof (WM-ID-3)."""
    return APIClient().post(ENROLL_URL, enroll_body(hostname=hostname, token=token), format='json', **http)


def _local(hostname):
    return auto_enroll_local_worker(hostname=hostname, machine_id=machine_id_for(hostname))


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
        token = reply_token(_enroll('column-host').json())
        Worker.objects.filter(hostname='column-host').update(is_active=False)

        assert _enroll('column-host', token=token).status_code == 200

        assert Worker.objects.get(hostname='column-host').is_active is False

    def test_the_source_address_is_parsed_and_first_ip_is_never_rewritten(self):
        """WM-ST-1: ``enroll_ip`` and ``first_ip`` at creation; only ``enroll_ip`` follows a re-enrollment."""
        first = _enroll('addr-host', HTTP_X_FORWARDED_FOR='203.0.113.7')
        worker = Worker.objects.get(hostname='addr-host')
        assert (worker.enroll_ip, worker.first_ip) == ('203.0.113.7', '203.0.113.7')

        _enroll('addr-host', token=reply_token(first.json()), HTTP_X_FORWARDED_FOR='198.51.100.9')

        worker.refresh_from_db()
        assert (worker.enroll_ip, worker.first_ip) == ('198.51.100.9', '203.0.113.7')

    def test_an_address_that_does_not_parse_is_stored_null(self):
        """WM-ST-1: null, never the raw text."""
        _enroll('junk-host', HTTP_X_FORWARDED_FOR='not an address')

        worker = Worker.objects.get(hostname='junk-host')
        assert (worker.enroll_ip, worker.first_ip) == (None, None)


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
        _local('local-box')

        worker = Worker.objects.get(hostname='local-box')
        assert (worker.approval, worker.accepted_by, worker.accepted_at is not None) == ('accepted', None, True)
        assert re.fullmatch(r'worker_[0-9a-f]{32}', worker.user.username)

    def test_an_existing_pending_row_is_never_upgraded(self):
        """WM-ENR-3: auto-enroll accepts only a row it creates."""
        Worker.objects.create(
            hostname='local-box', approval='pending', machine_id_hash=hash_machine_id(machine_id_for('local-box')),
        )

        _local('local-box')

        assert Worker.objects.get(hostname='local-box').approval == 'pending'

    def test_a_row_without_a_user_gets_a_new_one(self):
        """WM-ENR-3: a matched row whose user is null is relinked under the row lock."""
        worker = Worker.objects.create(
            hostname='local-box', approval='accepted', machine_id_hash=hash_machine_id(machine_id_for('local-box')),
        )

        _local('local-box')

        worker.refresh_from_db()
        assert worker.user is not None and worker.user.username == f'worker_{worker.uuid.hex}'

    def test_the_row_is_found_by_machine_id_and_keeps_its_approval(self):
        """WM-ENR-3 / WM-ID-3 rule 1: matched by the machine id, not the hostname; no second row; hostname follows."""
        first = _local('local-box')
        worker = Worker.objects.get()

        second = auto_enroll_local_worker(hostname='renamed-box', machine_id=machine_id_for('local-box'))

        assert Worker.objects.count() == 1 and second['worker_uuid'] == first['worker_uuid'] == str(worker.uuid)
        row = Worker.objects.get()
        assert (row.hostname, row.machine_id_hash, row.set_up_with_manager, row.approval) == (
            'renamed-box', hash_machine_id(machine_id_for('local-box')), True, 'accepted')

    def test_a_legacy_row_of_this_computer_adopts_the_machine_id(self):
        """WM-ID-3 rule 2: the flagged local row without an id (made before machine ids) is adopted, not duplicated."""
        legacy = Worker.objects.create(hostname='local-box', approval='accepted', set_up_with_manager=True)

        _local('local-box')

        legacy.refresh_from_db()
        assert Worker.objects.count() == 1 and legacy.machine_id_hash == hash_machine_id(machine_id_for('local-box'))

    def test_another_computers_legacy_row_with_this_hostname_is_never_adopted(self):
        """WM-ID-3 / Security: only this computer's own flagged row; a remote worker's row is not taken over."""
        remote = Worker.objects.create(hostname='local-box', approval='accepted', name='Remote', name_key='remote')

        envelope = _local('local-box')

        remote.refresh_from_db()
        assert remote.machine_id_hash is None and Worker.objects.count() == 2
        assert envelope['worker_uuid'] != str(remote.uuid) and envelope['name'] == 'local-box'

    def test_a_name_request_names_a_new_row_and_is_applied_to_an_existing_one(self):
        """WM-ENR-3 / WM-NM-4 / WM-NM-6: the request names a new row; a newer seq renames an existing row."""
        machine_id = machine_id_for('local-box')

        first = auto_enroll_local_worker('local-box', machine_id=machine_id, name_request={'seq': 1, 'name': 'Studio'})
        again = auto_enroll_local_worker('local-box', machine_id=machine_id, name_request={'seq': 2, 'name': 'Studio 2'})
        stale = auto_enroll_local_worker('local-box', machine_id=machine_id, name_request={'seq': 2, 'name': 'Studio 3'})

        assert (first['name'], again['name'], stale['name']) == ('Studio', 'Studio 2', 'Studio 2')
        assert Worker.objects.get().name_request_seq == 2

    @pytest.mark.parametrize('error', [worker_rows.MachineIdTaken, worker_matching.MachineIdRace])
    def test_a_lost_machine_id_race_is_matched_again_once(self, error):
        """WM-ID-3 Races: the first transaction loses on the machine id; the second matches and ends with one row."""
        real = auto_enroll.lock_candidates
        calls = []

        def lose_once(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise error()
            return real(*args, **kwargs)

        with mock.patch.object(auto_enroll, 'lock_candidates', lose_once):
            envelope = _local('local-box')

        assert len(calls) == 2 and Worker.objects.count() == 1
        assert envelope['worker_uuid'] == str(Worker.objects.get().uuid)

    @pytest.mark.parametrize('request_', [{'seq': 0, 'name': 'Studio'}, {'seq': True, 'name': 'Studio'},
                                          {'seq': 1, 'name': 'bad/name'}, {'seq': 1}, {}])
    def test_a_malformed_name_request_is_ignored(self, request_):
        """WM-NM-6: a seq that is not a strict int, or a name that breaks the rule, names nothing."""
        envelope = auto_enroll_local_worker('local-box', machine_id=machine_id_for('x'), name_request=request_)

        assert envelope['name'] == 'local-box' and Worker.objects.get().name_request_seq == 0
