# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Enrollment matching by machine id (WM-ID-3): rule 1 (the row with this machine id,
the 409 for an enrolled row without token proof) and rule 2 (legacy adoption).
Rule 3, the flood limits and the race are in ``test_enroll_new_rows.py``.
"""

from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from workers.models import Worker
from workers.services import worker_enrollment
from workers.services.machine_ids import hash_machine_id

from .enroll_helpers import ALREADY, Machine, _enroll_env, first_enrollment, snapshot  # noqa: F401 - the fixture

User = get_user_model()
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('behind_caddy')]


class TestRule1MachineIdMatch:
    def test_with_a_token_proof_the_approval_and_disabled_state_stay_and_the_token_is_wrapped(self):
        """WM-ID-3 rule 1: approval and ``disabled_*`` are kept, hostname and address follow, a fresh token is issued."""
        machine, worker = first_enrollment()
        disabled = timezone.now()
        Worker.objects.filter(pk=worker.pk).update(approval='accepted', accepted_at=disabled, disabled_at=disabled)
        old = machine.token

        machine.hostname = 'render-01-renamed'
        response = machine.enroll(http={'HTTP_X_FORWARDED_FOR': '198.51.100.9'})

        assert response.status_code == 200
        assert response.json()['payload'] | {'token_wrapped': True} == response.json()['payload']
        row = Worker.objects.get(pk=worker.pk)
        assert (row.approval, row.disabled_at, row.hostname, row.enroll_ip) == (
            'accepted', disabled, 'render-01-renamed', '198.51.100.9')
        assert response.json()['payload']['status'] == 'accepted'
        assert machine.token != old
        assert list(Token.objects.filter(user=row.user).values_list('key', flat=True)) == [machine.token]
        assert Worker.objects.count() == 1

    def test_without_a_token_proof_an_enrolled_row_is_refused_and_nothing_changes(self):
        """WM-ID-3 rule 1: 409 with the Force re-enroll / Remove text; token, approval, name, hostname unchanged."""
        machine, worker = first_enrollment()
        Worker.objects.filter(pk=worker.pk).update(approval='accepted')
        before = snapshot(worker)
        alerts = worker.notifications.count()

        machine.hostname = 'other-name'
        response = machine.enroll(proof=False, name='New Name', seq=2)

        assert response.status_code == 409
        assert response.json() == {'detail': ALREADY}
        assert snapshot(worker) == before
        assert worker.notifications.count() == alerts

    def test_a_pending_row_without_proof_gets_a_fresh_token_and_stays_pending(self):
        """WM-ID-3 rule 1 (lost answer): a pending row with a live token and no proof is not refused.

        It gets a fresh token (the old one is gone), stays pending, keeps its name, applies no name request,
        keeps the one open alert, and follows hostname and address.
        """
        machine, worker = first_enrollment(name='Studio', seq=1, http={'HTTP_X_FORWARDED_FOR': '203.0.113.1'})
        lost = machine.token
        machine.hostname = 'moved-host'

        response = machine.enroll(proof=False, name='Other', seq=5, http={'HTTP_X_FORWARDED_FOR': '203.0.113.2'})

        assert response.status_code == 200
        assert response.json()['payload'] | {'status': 'pending', 'name': 'Studio', 'token_wrapped': False} == (
            response.json()['payload'])
        row = Worker.objects.get(pk=worker.pk)
        assert (row.approval, row.name, row.name_request_seq, row.hostname, row.enroll_ip) == (
            'pending', 'Studio', 1, 'moved-host', '203.0.113.2')
        assert not Token.objects.filter(key=lost).exists()
        assert list(Token.objects.filter(user=row.user).values_list('key', flat=True)) == [machine.token]
        assert row.notifications.count() == 1 and Worker.objects.count() == 1

    def test_a_pending_row_whose_token_was_used_is_refused_and_nothing_changes(self):
        """WM-ID-3 rule 1: a heartbeat after the token moves ``last_seen`` past it; then it is 409 like an accepted row."""
        machine, worker = first_enrollment()
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Token {machine.token}')
        assert client.post('/api/heartbeat/', {'hostname': 'render-01'}, format='json').status_code == 200
        before = snapshot(worker)

        response = machine.enroll(proof=False)

        assert response.status_code == 409 and response.json() == {'detail': ALREADY}
        assert snapshot(worker) == before

    def test_a_disabled_pending_row_is_answered_the_same_way(self):
        """WM-ID-3 rule 1 (lost answer): whatever ``disabled_*`` says, a pending row is answered."""
        machine, worker = first_enrollment()
        Worker.objects.filter(pk=worker.pk).update(disabled_at=timezone.now())

        assert machine.enroll(proof=False).status_code == 200

    def test_a_token_proof_of_another_token_counts_as_no_proof(self):
        """WM-ID-3: a wrong token proof is "no token proof": 409, never 401."""
        machine, worker = first_enrollment()
        Worker.objects.filter(pk=worker.pk).update(approval='accepted')
        machine.token = '0' * 40

        assert machine.enroll().status_code == 409

    @pytest.mark.parametrize('how', ['token_deleted', 'user_deleted'])
    def test_a_row_without_a_live_token_goes_back_to_pending_keeping_its_name(self, how):
        """WM-ID-3 rule 1 (Force re-enroll / Revoke token): pending again, name and ``disabled_*`` kept, token issued."""
        machine, worker = first_enrollment()
        stamp = timezone.now()
        Worker.objects.filter(pk=worker.pk).update(
            approval='accepted', accepted_at=stamp, name='Kept', name_key='kept', disabled_at=stamp)
        if how == 'token_deleted':
            Token.objects.filter(user=worker.user).delete()
        else:
            old_user = worker.user
            Worker.objects.filter(pk=worker.pk).update(user=None)
            old_user.delete()

        machine.hostname = 'moved-host'
        response = machine.enroll(proof=False, name='Ignored', seq=9)

        assert response.status_code == 200
        payload = response.json()['payload']
        assert (payload['status'], payload['name'], payload['token_wrapped']) == ('pending', 'Kept', False)
        row = Worker.objects.get(pk=worker.pk)
        assert (row.approval, row.accepted_at, row.name, row.disabled_at, row.hostname, row.name_request_seq) == (
            'pending', None, 'Kept', stamp, 'moved-host', 0)
        assert Token.objects.get(user=row.user).key == machine.token
        assert Worker.objects.count() == 1


class TestRule2LegacyRows:
    def _legacy(self, hostname='old-host'):
        """A row enrolled before machine ids: no hash, a live token."""
        machine = Machine(hostname)
        assert machine.enroll().status_code == 200
        worker = Worker.objects.get(machine_id_hash=hash_machine_id(machine.machine_id))
        Worker.objects.filter(pk=worker.pk).update(machine_id_hash=None, approval='accepted')
        return machine, worker

    def test_the_proof_of_the_legacy_token_adopts_the_machine_id_and_keeps_approval(self):
        """WM-ID-3 rule 2: the row adopts the id (conditional update), keeps its approval; the token is wrapped."""
        machine, worker = self._legacy()

        response = machine.enroll()

        assert response.status_code == 200 and response.json()['payload']['token_wrapped'] is True
        row = Worker.objects.get(pk=worker.pk)
        assert (row.approval, row.machine_id_hash) == ('accepted', hash_machine_id(machine.machine_id))
        assert Worker.objects.count() == 1

    def test_without_the_proof_the_legacy_row_is_untouched_and_a_new_pending_row_is_made(self):
        """WM-ID-3 rule 2: no token proof, no match; the other row and its token are never touched."""
        machine, worker = self._legacy()
        before = snapshot(worker)

        response = machine.enroll(proof=False)

        assert response.status_code == 200 and response.json()['payload']['status'] == 'pending'
        assert snapshot(worker) == before
        assert Worker.objects.count() == 2

    def test_legacy_adoption_applies_the_name_request(self):
        """WM-ID-3 rule 2 / WM-NM-6: the adopting enrollment's name request is applied and alerts (accepted row)."""
        machine, worker = self._legacy()
        Worker.objects.filter(pk=worker.pk).update(name='Old Name', name_key='old name')

        assert machine.enroll(name='New Name', seq=2).status_code == 200

        row = Worker.objects.get(pk=worker.pk)
        assert (row.name, row.name_request_seq) == ('New Name', 2)
        assert row.notifications.filter(kind='worker_renamed').count() == 1

    def test_the_proof_is_checked_against_every_legacy_candidate(self):
        """WM-ID-3: with two legacy rows of one hostname the proof adopts the one whose token it matches."""
        first_machine, first = self._legacy('twin-host')
        second_machine = Machine('twin-host', machine_id='11111111-2222-4333-8444-555555555555')
        assert second_machine.enroll().status_code == 200
        second = Worker.objects.get(machine_id_hash=hash_machine_id(second_machine.machine_id))
        Worker.objects.filter(pk=second.pk).update(machine_id_hash=None, approval='accepted')
        before = snapshot(first)

        assert second_machine.enroll().status_code == 200

        assert Worker.objects.get(pk=second.pk).machine_id_hash == hash_machine_id(second_machine.machine_id)
        assert snapshot(first) == before and first_machine.token is not None

    def test_a_token_proof_for_another_hostname_does_not_match_a_legacy_row(self):
        """WM-ID-3: legacy candidates are those with this hostname only."""
        machine, worker = self._legacy('one-host')
        machine.hostname = 'another-host'

        response = machine.enroll()

        assert response.status_code == 200 and response.json()['payload']['status'] == 'pending'
        assert Worker.objects.get(pk=worker.pk).machine_id_hash is None

    def test_a_lost_conditional_update_is_not_a_match(self):
        """WM-ID-3: the adopt is ``machine_id_hash__isnull=True``; a row that got an id meanwhile is skipped."""
        machine, worker = self._legacy()
        with mock.patch.object(worker_enrollment, 'adopt_machine_id', return_value=False):
            response = machine.enroll()

        assert response.status_code == 200 and response.json()['payload']['status'] == 'pending'
        assert Worker.objects.get(pk=worker.pk).machine_id_hash is None
