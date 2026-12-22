# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Enrollment of a new machine (WM-ID-3 rule 3, WM-ENR-4, WM-NM-4): a new pending row,
the flood limits and the race on ``machine_id_hash``.
"""

import uuid
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.authtoken.models import Token

from tests.unit.manager._enroll_body import machine_id_for
from workers.models import Worker
from workers.services import worker_enrollment, worker_matching
from workers.services.machine_ids import hash_machine_id

from .enroll_helpers import ALREADY, Machine, _enroll_env, enroll, first_enrollment, snapshot  # noqa: F401 - the fixture

User = get_user_model()
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('behind_caddy')]


class TestRule3NewRow:
    def test_a_second_computer_with_the_same_hostname_is_its_own_pending_worker(self):
        """WM-ID-3 rule 3 / Security: same hostname, other machine id: a new row; the first row and token are untouched."""
        machine, worker = first_enrollment('studio')
        Worker.objects.filter(pk=worker.pk).update(approval='accepted')
        before = snapshot(worker)

        other = Machine('studio', machine_id='aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee')
        response = other.enroll()

        assert response.status_code == 200
        assert response.json()['payload']['status'] == 'pending' and response.json()['payload']['name'] == 'studio (2)'
        assert snapshot(worker) == before
        assert Worker.objects.count() == 2

    def test_the_new_row_takes_the_requested_name_and_seq_and_keeps_only_the_hashed_machine_id(self):
        """WM-ID-3 / WM-NM-6: requested name and seq stored, only the hash of the machine id kept."""
        machine = Machine('request-host')
        response = machine.enroll(name='Render 01', seq=4)

        row = Worker.objects.get()
        assert response.json()['payload']['name'] == 'Render 01'
        assert (row.name, row.name_request_seq, row.approval) == ('Render 01', 4, 'pending')
        assert row.machine_id_hash == hash_machine_id(machine.machine_id) != machine.machine_id

    def test_a_taken_requested_name_gets_the_automatic_suffix_on_a_new_row(self):
        """WM-NM-4: the suffix rule is for new rows."""
        Worker.objects.create(hostname='elsewhere', name='Render 01', name_key='render 01', approval='accepted')

        response = Machine('request-host').enroll(name='Render 01', seq=1)

        assert response.json()['payload']['name'] == 'Render 01 (2)'

    def test_a_name_without_a_seq_is_not_a_request(self):
        """WM-NM-5: a name travels with its seq; alone it names nothing (the hostname does)."""
        assert Machine('plain-host').enroll(name='Ignored').json()['payload']['name'] == 'plain-host'

    def test_candidates_are_locked_in_pk_order_through_lock_own_rows(self):
        """WM-ID-3 Locking: candidate pks first, then ``lock_own_rows(... order_by('pk'))`` on the locked set."""
        seen = []
        real = worker_matching.lock_own_rows

        def spy(queryset, *related, **kwargs):
            seen.append(queryset.query.order_by)
            return real(queryset, *related, **kwargs)

        machine, _worker = first_enrollment()
        with mock.patch.object(worker_matching, 'lock_own_rows', spy):
            machine.enroll()

        assert seen == [('pk',)]


class TestFloodLimits:
    def test_the_twenty_first_pending_worker_is_429(self):
        """WM-ENR-4: at most 20 workers waiting for approval."""
        for number in range(20):
            Worker.objects.create(hostname=f'wait-{number}', name=f'Wait {number}', name_key=f'wait {number}')

        response = enroll('late-host')

        assert response.status_code == 429
        assert response.json() == {'detail': 'Too many workers are waiting for approval.'}
        assert not Worker.objects.filter(hostname='late-host').exists()

    def test_a_re_enrollment_is_not_a_new_row_at_the_cap(self):
        """WM-ENR-4: the caps are for new rows only."""
        machine, worker = first_enrollment()
        for number in range(20):
            Worker.objects.create(hostname=f'wait-{number}', name=f'Wait {number}', name_key=f'wait {number}')

        assert machine.enroll().status_code == 200

    def test_ten_new_rows_per_source_address_per_hour(self):
        """WM-ENR-4: counted in the database by ``first_ip`` and ``first_seen``; a re-enrollment does not count."""
        http = {'HTTP_X_FORWARDED_FOR': '203.0.113.50'}
        for number in range(10):
            assert enroll(f'flood-{number}', http=http).status_code == 200
            Worker.objects.filter(hostname=f'flood-{number}').update(approval='accepted')

        refused = enroll('flood-10', http=http)
        elsewhere = enroll('flood-11', http={'HTTP_X_FORWARDED_FOR': '203.0.113.51'})

        assert refused.status_code == 429
        assert refused.json() == {'detail': 'Too many new workers from this address. Try again later.'}
        assert elsewhere.status_code == 200

    def test_failed_proofs_do_not_block_another_address_of_the_same_ipv6_64(self):
        """#591: the failed-proof limit counts the whole address, so one bad worker does not lock out its LAN."""
        def wrong(address):
            return enroll('six-bad', key='00000000000000PP', http={'HTTP_X_FORWARDED_FOR': address}).status_code

        assert [wrong('2001:db8:0:1::1') for _ in range(6)] == [403] * 5 + [429]
        assert wrong('2001:db8:0:1::2') == 403

    def test_a_re_enrollment_at_the_address_limit_is_not_a_new_row(self):
        """WM-ENR-4: a re-enrollment from the address at its limit succeeds and leaves ``first_seen`` and ``first_ip``."""
        http = {'HTTP_X_FORWARDED_FOR': '203.0.113.70'}
        machines = [Machine(f'again-{number}') for number in range(10)]
        for machine in machines:
            assert machine.enroll(http=http).status_code == 200
            Worker.objects.filter(hostname=machine.hostname).update(approval='accepted')
        before = Worker.objects.get(hostname='again-0')

        assert machines[0].enroll(http=http).status_code == 200  # a new row from here would be the 11th: 429
        assert enroll('again-new', http=http).status_code == 429

        after = Worker.objects.get(hostname='again-0')
        assert (after.first_seen, after.first_ip) == (before.first_seen, before.first_ip)

    def test_rows_older_than_an_hour_do_not_count(self):
        """WM-ENR-4: the window is the last hour of ``first_seen``."""
        http = {'HTTP_X_FORWARDED_FOR': '203.0.113.60'}
        for number in range(10):
            assert enroll(f'old-{number}', http=http).status_code == 200
            Worker.objects.filter(hostname=f'old-{number}').update(approval='accepted')
        Worker.objects.update(first_seen=timezone.now() - timedelta(hours=2))

        assert enroll('fresh-after-an-hour', http=http).status_code == 200

    def test_an_address_that_does_not_parse_shares_one_bucket(self):
        """WM-ENR-4: a source address that does not parse is counted together, never unlimited."""
        http = {'HTTP_X_FORWARDED_FOR': 'not an address'}
        for number in range(10):
            assert enroll(f'junk-{number}', http=http).status_code == 200
            Worker.objects.filter(hostname=f'junk-{number}').update(approval='accepted')

        assert enroll('junk-10', http=http).status_code == 429


class TestMachineIdRace:
    def _lose_the_lookup(self):
        """``lock_candidates`` finds nothing the first time: the other enrollment commits between select and insert."""
        real = worker_matching.lock_candidates
        calls = []

        def stale_then_real(*args, **kwargs):
            calls.append(args)
            return [] if len(calls) == 1 else real(*args, **kwargs)

        return mock.patch.object(worker_enrollment, 'lock_candidates', stale_then_real), calls

    def test_two_first_enrollments_of_one_machine_resolve_as_rule_1_then_409(self):
        """WM-ID-3 Races: the insert loses on ``machine_id_hash``; matched again as rule 1; no proof: 409."""
        machine, worker = first_enrollment()
        Worker.objects.filter(pk=worker.pk).update(approval='accepted')
        users = User.objects.count()
        patch, calls = self._lose_the_lookup()

        with patch:
            response = Machine('render-01').enroll(proof=False)

        assert response.status_code == 409 and response.json() == {'detail': ALREADY}
        assert len(calls) == 2  # the second attempt is a new transaction whose plain select sees the other row
        assert User.objects.count() == users and Worker.objects.count() == 1

    def test_with_a_token_proof_the_race_is_a_re_enrollment(self):
        """WM-ID-3 Races: the same race with a token proof ends as rule 1 with the row's approval."""
        machine, worker = first_enrollment()
        patch, _calls = self._lose_the_lookup()

        with patch:
            response = machine.enroll()

        assert response.status_code == 200 and Worker.objects.count() == 1

    def test_a_race_that_keeps_losing_is_409(self):
        """WM-ID-3 Races: resolved once, then 409."""
        first_enrollment()
        with mock.patch.object(worker_enrollment, 'lock_candidates', return_value=[]):
            response = Machine('render-01').enroll(proof=False)

        assert response.status_code == 409 and response.json() == {'detail': ALREADY}


def test_the_machine_id_is_never_stored_or_returned_in_clear():
    """Security: only the SHA-256 is kept; neither form is in the answer."""
    machine = Machine('secret-host')
    response = machine.enroll()

    stored = Worker.objects.get().machine_id_hash
    assert stored == hash_machine_id(machine_id_for('secret-host'))
    assert machine.machine_id not in response.content.decode() and stored not in response.content.decode()


def test_no_usable_worker_user_fails_without_rows_or_token():
    """#222: all ten candidate user names privileged: 500, no token, no Worker."""
    fixed = uuid.uuid4()
    base = f'worker_{fixed.hex}'
    for name in [base] + [f'{base}_{n}' for n in range(1, 10)]:
        User.objects.create_user(name, is_staff=True)

    # caplog does not see ``workers.*`` records, so the module logger is patched.
    with mock.patch('workers.services.worker_rows.uuid', SimpleNamespace(uuid4=lambda: fixed)), \
            mock.patch('workers.services.worker_users.logger') as log:
        response = Machine('taken-host').enroll()

    assert response.status_code == 500
    assert 'after 10 attempts' in log.error.call_args.args[0]
    assert not Worker.objects.exists()
    assert not Token.objects.exists()
