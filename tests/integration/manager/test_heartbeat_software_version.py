# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
FR-VC-3 and FR-VC-4: the heartbeat stores the worker's reported software
version, blanks a bad or missing one without failing, and the heartbeat
answer carries neither ``software_version`` nor ``version_status``.
"""

import pytest

from workers.models import Worker

from .token_admin_helpers import HEARTBEAT_URL

pytestmark = pytest.mark.django_db
REGISTRATION = {'os': 'Linux', 'ip_address': '10.0.0.5', 'available_tools': {}}


@pytest.fixture
def beat(make_worker_client):
    """``(worker, post)`` where ``post(**body)`` sends a heartbeat of the worker (hostname filled in)."""
    worker, client, _token = make_worker_client('version-host')

    def post(**body):
        body.setdefault('hostname', worker.hostname)
        return client.post(HEARTBEAT_URL, body, format='json')
    return worker, post


def _stored(worker):
    return Worker.objects.get(pk=worker.pk).software_version


@pytest.mark.parametrize('extra', [{}, REGISTRATION], ids=['periodic', 'registration'])
class TestSoftwareVersionHeartbeat:

    def test_a_valid_version_is_stored(self, beat, extra):
        """FR-VC-3: both handlers store the reported version."""
        worker, post = beat

        assert post(software_version='1.4.2', **extra).status_code == 200

        assert _stored(worker) == '1.4.2'

    def test_a_bad_version_is_blanked_and_the_heartbeat_succeeds(self, beat, extra):
        """FR-VC-3: a bad value stores ``''`` and never fails the heartbeat."""
        worker, post = beat
        Worker.objects.filter(pk=worker.pk).update(software_version='1.0.0')

        assert post(software_version='1.0\n', **extra).status_code == 200

        assert _stored(worker) == ''

    def test_a_missing_key_stores_empty(self, beat, extra):
        """FR-VC-3: a worker that stops reporting a version is stored as ''."""
        worker, post = beat
        Worker.objects.filter(pk=worker.pk).update(software_version='1.0.0')

        assert post(**extra).status_code == 200

        assert _stored(worker) == ''


def test_the_answer_has_neither_field(beat):
    """FR-VC-4: the heartbeat answer leaves out ``software_version`` and ``version_status``."""
    _worker, post = beat

    body = post(software_version='1.4.2').json()

    assert 'software_version' not in body
    assert 'version_status' not in body
