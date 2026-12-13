# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The registration heartbeat binds the worker's machine id to its row (WM-ID-4):
set once on a row without one, and a different id is refused (a token copied
into a fresh install).
"""

import pytest

from tests.unit.manager._enroll_body import machine_id_for
from workers.models import Worker
from workers.services.machine_ids import hash_machine_id

from .token_admin_helpers import HEARTBEAT_URL

pytestmark = pytest.mark.django_db
REGISTRATION = {'os': 'Linux', 'ip_address': '10.0.0.5', 'available_tools': {}}
MACHINE_ID = machine_id_for('bound-host')
OTHER_ID = machine_id_for('another-host')


@pytest.fixture
def register(make_worker_client):
    """``(worker, post)``: ``post(**body)`` sends a registration heartbeat of an accepted worker."""
    worker, client, _token = make_worker_client('bound-host')

    def post(**body):
        return client.post(HEARTBEAT_URL, {'hostname': 'bound-host', **REGISTRATION, **body}, format='json')
    return worker, post


def _hash(worker):
    return Worker.objects.get(pk=worker.pk).machine_id_hash


def test_a_row_without_a_machine_id_gets_the_hash_of_the_reported_one(register):
    """WM-ID-4: set with a conditional update and re-read; only the hash is stored."""
    worker, post = register

    response = post(machine_id=MACHINE_ID)

    assert response.status_code == 200
    assert _hash(worker) == hash_machine_id(MACHINE_ID)
    assert MACHINE_ID not in response.content.decode() and _hash(worker) not in response.content.decode()


def test_the_same_id_again_is_fine(register):
    """WM-ID-4: a registration repeats the id of every start."""
    worker, post = register
    post(machine_id=MACHINE_ID)

    assert post(machine_id=MACHINE_ID).status_code == 200


def test_a_different_id_is_403_reenroll_and_nothing_changes(register):
    """WM-ID-4: a token copied into another install reports another id: 403, the row keeps its own."""
    worker, post = register
    post(machine_id=MACHINE_ID)

    response = post(machine_id=OTHER_ID, os='Windows')

    assert response.status_code == 403 and 're-enroll' in response.json()['detail'].lower()
    assert _hash(worker) == hash_machine_id(MACHINE_ID)
    assert Worker.objects.get(pk=worker.pk).os != 'Windows'


def test_an_id_that_belongs_to_another_row_is_403(register, make_worker_client):
    """WM-ID-4: the unique ``machine_id_hash`` (an ``IntegrityError``) is the same 403."""
    worker, post = register
    other, _client, _token = make_worker_client('other-host')
    Worker.objects.filter(pk=other.pk).update(machine_id_hash=hash_machine_id(MACHINE_ID))

    response = post(machine_id=MACHINE_ID)

    assert response.status_code == 403
    assert _hash(worker) is None


@pytest.mark.parametrize('bad', ['not-a-uuid', MACHINE_ID.upper(), 5, ['x']])
def test_a_machine_id_of_the_wrong_shape_is_400_and_writes_nothing(register, bad):
    """WM-ID-4: the shape is the canonical lowercase uuid; checked before any write."""
    worker, post = register

    assert post(machine_id=bad).status_code == 400
    assert _hash(worker) is None


def test_no_machine_id_and_the_periodic_heartbeat_leave_the_row_alone(register, make_worker_client):
    """WM-ID-4: absent means nothing to check; only the registration binds."""
    worker, post = register
    assert post().status_code == 200
    _w, client, _token = make_worker_client('periodic-host')

    body = {'hostname': 'periodic-host', 'machine_id': MACHINE_ID}
    assert client.post(HEARTBEAT_URL, body, format='json').status_code == 200
    assert _hash(worker) is None and _hash(_w) is None
