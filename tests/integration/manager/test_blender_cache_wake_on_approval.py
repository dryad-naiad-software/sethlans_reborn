# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#497: the Blender cache runner is woken when the accepted workers change, and
only then.  A pending worker's platform changes nothing wanted; Accept of a
worker with a platform and the Remove of an accepted worker with a platform do.
"""

import pytest

from workers.models import Worker
from workers.services.blender_cache import runner

from .token_admin_helpers import HEARTBEAT_URL, accept_body

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _manager_id(ready_runtime_state):
    """Accept needs the verify code, which needs the manager id."""


@pytest.fixture
def woken(monkeypatch):
    calls = []
    monkeypatch.setattr(runner, 'reconcile_and_wake', lambda: calls.append(True))
    return calls


def _register(client, capture):
    with capture(execute=True):
        response = client.post(HEARTBEAT_URL, {
            'hostname': 'wake-host', 'os': 'Linux', 'blender_platform': 'linux-x64', 'available_tools': {},
        }, format='json')
    assert response.status_code == 200, response.content


def test_a_pending_workers_platform_does_not_wake_the_runner(
        make_worker_client, woken, django_capture_on_commit_callbacks):
    """#497: registration of a pending worker wants nothing, so no round runs."""
    worker, client, _token = make_worker_client('wake-host')
    Worker.objects.filter(pk=worker.pk).update(approval='pending')

    _register(client, django_capture_on_commit_callbacks)

    assert Worker.objects.get(pk=worker.pk).blender_platform == 'linux-x64'  # the platform branch was reached
    assert woken == []


def test_an_accepted_workers_platform_wakes_the_runner(
        make_worker_client, woken, django_capture_on_commit_callbacks):
    """#497: registration of an accepted worker with a new platform still wakes it."""
    _worker, client, _token = make_worker_client('wake-host')

    _register(client, django_capture_on_commit_callbacks)

    assert woken == [True]


def test_accept_of_a_worker_without_a_platform_waits_for_its_registration(
        make_worker_client, admin_client, woken, django_capture_on_commit_callbacks):
    """#497: Accept before the first registration wakes nothing; the registration then wakes once."""
    worker, client, _token = make_worker_client('wake-host')
    Worker.objects.filter(pk=worker.pk).update(approval='pending', blender_platform='')

    with django_capture_on_commit_callbacks(execute=True):
        accept = admin_client.post(f'{HEARTBEAT_URL}{worker.uuid}/accept/', accept_body(worker), format='json')
        assert accept.status_code == 200
    assert woken == []

    _register(client, django_capture_on_commit_callbacks)
    assert woken == [True]


def test_accept_wakes_the_runner_after_commit(
        make_worker_client, admin_client, woken, django_capture_on_commit_callbacks):
    """#497: Accept of a worker with a platform wakes after commit; a second Accept does not."""
    worker, _client, _token = make_worker_client('wake-host')
    Worker.objects.filter(pk=worker.pk).update(approval='pending', blender_platform='linux-x64')
    url = f'{HEARTBEAT_URL}{worker.uuid}/accept/'

    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        assert admin_client.post(url, accept_body(worker), format='json').status_code == 200
    assert woken == []
    for callback in callbacks:
        callback()
    assert woken == [True]

    with django_capture_on_commit_callbacks(execute=True):
        assert admin_client.post(url, accept_body(worker), format='json').status_code == 200
    assert woken == [True]


@pytest.mark.parametrize('approval, platform, expected', [
    ('accepted', 'linux-x64', [True]), ('pending', 'linux-x64', []), ('accepted', '', []),
])
def test_remove_wakes_the_runner_only_for_an_accepted_worker_with_a_platform(
        make_worker_client, admin_client, woken, django_capture_on_commit_callbacks, approval, platform, expected):
    """#497: removing an accepted worker with a platform may shrink the wanted set; the others cannot."""
    worker, _client, _token = make_worker_client('wake-host')
    Worker.objects.filter(pk=worker.pk).update(approval=approval, blender_platform=platform)
    assert admin_client.post(f'{HEARTBEAT_URL}{worker.uuid}/disable/').status_code == 200

    with django_capture_on_commit_callbacks(execute=True):
        assert admin_client.delete(f'{HEARTBEAT_URL}{worker.uuid}/').status_code == 204

    assert woken == expected
