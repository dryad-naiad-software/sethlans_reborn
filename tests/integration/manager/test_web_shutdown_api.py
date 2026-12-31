# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``/api/system/shutdown/`` (#887): the admin's "Shut down" and what it says in Docker."""

import pytest

from sethlans_manager import shutdown_request, waitress_launcher

URL = '/api/system/shutdown/'

pytestmark = pytest.mark.django_db


@pytest.fixture
def ask(mocker, monkeypatch):
    monkeypatch.delenv('SETHLANS_MANAGER_IN_CONTAINER', raising=False)
    return mocker.patch.object(shutdown_request, 'ask')


def test_an_admin_starts_the_managers_own_stop(admin_client, ask):
    """#887: the stop a stop signal starts, never a signal to its own process."""
    assert admin_client.get(URL).json() == {'available': True}
    ask.assert_not_called()

    answer = admin_client.post(URL)

    assert (answer.status_code, answer.json()) == (200, {'status': 'shutting_down'})
    ask.assert_called_once_with(waitress_launcher.stop_asked)


def test_in_docker_it_refuses_and_says_how_to_stop(admin_client, ask, monkeypatch):
    """#887: the container's restart policy would start the manager again."""
    monkeypatch.setenv('SETHLANS_MANAGER_IN_CONTAINER', '1')
    assert admin_client.get(URL).json() == {'available': False}

    answer = admin_client.post(URL)

    assert (answer.status_code, answer.json()['code']) == (409, 'runs_in_docker')
    assert 'docker compose stop' in answer.json()['detail']
    ask.assert_not_called()
