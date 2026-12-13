# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Enrollment request checks and what a request changes on a matched row:
the ``issued_at`` window and nonce lifetime (WM-ID-2), the proof lines a
relay cannot change, a malformed token proof (WM-ID-3), name requests on
re-enrollment (WM-NM-6) and the "waiting for approval" alert (WM-ENR-5).
"""

import time
from types import SimpleNamespace

import pytest
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from workers.constants_worker import NotificationKind
from workers.models import Notification, Worker

from .enroll_helpers import ENROLL_URL, Machine, enroll, enroll_body

pytestmark = pytest.mark.django_db
NOW = 1_800_000_000


@pytest.fixture(autouse=True)
def _enroll_env(seeded_enrollment_key, ready_runtime_state, reset_enroll_module_state, default_version):
    """Everything ``POST /api/enroll/`` needs."""
    return reset_enroll_module_state


@pytest.fixture
def clock(monkeypatch, reset_enroll_module_state):
    """The enroll view's clock fixed at ``NOW`` (only the view's own ``time``)."""
    monkeypatch.setattr(reset_enroll_module_state, 'time', SimpleNamespace(time=lambda: NOW))


def _post(body):
    return APIClient().post(ENROLL_URL, body, format='json')


class TestIssuedAtWindow:
    @pytest.mark.parametrize('offset, status', [
        (-300, 200), (-301, 403), (60, 200), (61, 403), (0, 200),
    ], ids=['300_back', '301_back', '60_ahead', '61_ahead', 'now'])
    def test_at_most_300_s_back_and_60_s_ahead(self, clock, offset, status):
        """WM-ID-2: older than 300 s or more than 60 s ahead is refused."""
        response = enroll('window-host', issued_at=NOW + offset)

        assert response.status_code == status
        if status == 403:
            assert 'clock' in response.json()['detail'] and not Worker.objects.exists()

    def test_a_refused_time_counts_against_the_limiter_and_does_not_burn_the_nonce(self, reset_enroll_module_state):
        """WM-ENR-1: the window is part of the proof step: failures count; the nonce is only recorded after it."""
        body = enroll_body(hostname='late-host', issued_at=int(time.time()) - 1000)

        assert _post(body).status_code == 403
        assert len(reset_enroll_module_state._rate_limiter._attempts) == 1
        assert body['nonce'] not in reset_enroll_module_state._nonce_store._seen

    def test_five_stale_requests_then_429(self):
        """WM-ENR-1: the per-IP limiter runs first and the window failures feed it."""
        for _ in range(5):
            assert enroll('late-host', issued_at=int(time.time()) - 1000).status_code == 403

        assert enroll('late-host').status_code == 429


class TestNonce:
    def test_a_nonce_is_kept_600_seconds_and_refused_again(self, reset_enroll_module_state):
        """WM-ID-2: nonces outlive the 300 s window: still refused 400 s later."""
        body = enroll_body(hostname='replay-host')
        assert _post(body).status_code == 200
        store = reset_enroll_module_state._nonce_store
        store._seen[body['nonce']] -= 400

        again = _post(body)

        assert (store._ttl, again.status_code, again.json()) == (600, 400, {'detail': 'Replayed nonce.'})


class TestProofLines:
    def test_a_relay_cannot_change_a_signed_line(self):
        """WM-ID-2: the view builds the proof message from the body, so a changed line breaks the proof."""
        body = enroll_body(hostname='signed-host', name='Render 01', seq=7)
        body['name'] = 'Other Name'

        response = _post(body)

        assert response.status_code == 403 and not Worker.objects.exists()

    def test_dropping_the_seq_breaks_the_proof(self):
        """WM-ID-2: an absent seq is an empty line, not a free field."""
        body = enroll_body(hostname='signed-host', name='Render 01', seq=7)
        del body['name_request_seq']

        assert _post(body).status_code == 403

    @pytest.mark.parametrize('seq', [True, '5', 5.0, 0])
    def test_a_seq_that_is_not_a_json_integer_is_400_before_any_proof(self, seq, reset_enroll_module_state):
        """WM-NM-6: strict ints; a bad shape never reaches (or counts against) the proof."""
        body = enroll_body(hostname='shape-host', name='Render 01', seq=5)
        body['name_request_seq'] = seq

        assert _post(body).status_code == 400
        assert not reset_enroll_module_state._rate_limiter._attempts

    @pytest.mark.parametrize('bad', ['', 'xyz', 5, None, ['0' * 64], 'A' * 64])
    def test_a_badly_shaped_token_proof_is_no_token_proof_never_an_error(self, bad):
        """WM-ID-3: a new machine enrolls normally; an enrolled one is 409 (not 400, not 401)."""
        machine = Machine('shape-host')
        body = enroll_body(hostname='shape-host', machine_id=machine.machine_id)
        body['token_proof'] = bad
        assert _post(body).status_code == 200
        Worker.objects.update(approval='accepted')

        again = enroll_body(hostname='shape-host', machine_id=machine.machine_id)
        again['token_proof'] = bad

        assert _post(again).status_code == 409


def _accepted(machine):
    Worker.objects.filter(machine_id_hash__isnull=False, hostname=machine.hostname).update(
        approval='accepted', name='Old Name', name_key='old name')
    return Worker.objects.get(hostname=machine.hostname)


class TestNameRequests:
    def test_an_accepted_row_applies_a_newer_request_and_raises_the_renamed_alert(self):
        """WM-NM-6: a free name is written with its seq; the worker's own rename of an accepted row alerts."""
        machine = Machine('rename-host')
        machine.enroll()
        worker = _accepted(machine)

        response = machine.enroll(name='New Name', seq=3)

        row = Worker.objects.get(pk=worker.pk)
        assert (response.json()['payload']['name'], row.name, row.name_request_seq) == ('New Name', 'New Name', 3)
        alert = Notification.objects.get(kind=NotificationKind.WORKER_RENAMED)
        assert (alert.previous_name, alert.worker_name, alert.message) == (
            'Old Name', 'New Name', 'Old Name renamed itself to New Name')

    @pytest.mark.parametrize('seq', [3, 2], ids=['equal_seq', 'smaller_seq'])
    def test_an_equal_or_smaller_seq_writes_nothing(self, seq):
        """WM-NM-6: a duplicate and an overtaken request change nothing."""
        machine = Machine('rename-host')
        machine.enroll()
        worker = _accepted(machine)
        Worker.objects.filter(pk=worker.pk).update(name_request_seq=3)

        machine.enroll(name='Other Name', seq=seq)

        row = Worker.objects.get(pk=worker.pk)
        assert (row.name, row.name_request_seq) == ('Old Name', 3)
        assert not Notification.objects.filter(kind=NotificationKind.WORKER_RENAMED).exists()

    def test_a_taken_name_is_not_applied_and_gets_no_suffix(self):
        """WM-NM-6: another row's key (any case) is neither applied nor recorded."""
        Worker.objects.create(hostname='x', name='Taken', name_key='taken', approval='accepted')
        machine = Machine('rename-host')
        machine.enroll()
        worker = _accepted(machine)

        response = machine.enroll(name='TAKEN', seq=5)

        row = Worker.objects.get(pk=worker.pk)
        assert response.status_code == 200 and (row.name, row.name_request_seq) == ('Old Name', 0)

    def test_a_pending_row_renamed_by_its_worker_raises_no_alert(self):
        """WM-NM-6: only an accepted worker's own rename alerts."""
        machine = Machine('rename-host')
        machine.enroll()

        machine.enroll(name='New Name', seq=2)

        assert Worker.objects.get().name == 'New Name'
        assert not Notification.objects.filter(kind=NotificationKind.WORKER_RENAMED).exists()


class TestWaitingAlert:
    def test_a_new_pending_row_raises_one_alert_with_a_link_by_uuid(self):
        """WM-ENR-5: "<name> is waiting for approval", kind worker_pending, link /workers/<uuid>, name copied."""
        enroll('alert-host', name='Render 01', seq=1)

        worker = Worker.objects.get()
        alert = Notification.objects.get()
        assert (alert.kind, alert.message, alert.worker_name, alert.link, alert.worker) == (
            NotificationKind.WORKER_PENDING, 'Render 01 is waiting for approval', 'Render 01',
            f'/workers/{worker.uuid}', worker)

    def test_a_re_enrollment_with_proof_raises_none(self):
        """WM-ENR-5: a row that keeps its approval raises nothing new."""
        machine = Machine('alert-host')
        machine.enroll()
        Notification.objects.update(acknowledged_at='2026-01-01T00:00:00Z')

        machine.enroll()

        assert Notification.objects.count() == 1

    def test_a_row_sent_back_to_pending_raises_one_alert_and_never_a_second_open_one(self):
        """WM-ENR-5: at most one unacknowledged alert per worker and kind; a new one once it is acknowledged."""
        machine = Machine('alert-host')
        machine.enroll()
        worker = Worker.objects.get()
        Worker.objects.filter(pk=worker.pk).update(approval='accepted')
        Notification.objects.update(acknowledged_at='2026-01-01T00:00:00Z')

        Token.objects.filter(user=worker.user).delete()
        assert machine.enroll(proof=False).status_code == 200
        assert Notification.objects.filter(acknowledged_at__isnull=True).count() == 1

        Token.objects.filter(user=worker.user).delete()
        assert machine.enroll(proof=False).status_code == 200
        assert Notification.objects.filter(acknowledged_at__isnull=True).count() == 1
