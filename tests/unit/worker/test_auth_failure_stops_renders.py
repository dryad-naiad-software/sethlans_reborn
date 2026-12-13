# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""WM-PA-5: an authentication failure stops running renders like a take-back, Blender and Unreal."""
from types import SimpleNamespace

import pytest

from sethlans_worker_agent import agent_loop, api_auth, api_extras, blender_stop, config, config_store, system_monitor
from sethlans_worker_agent.unreal_executor.cancel_watch import CancelCause, CancelWatcher


def _response(status, detail=None, token=None):
    """A manager answer; ``token`` is the one its request carried (none: ``response.request`` is missing)."""
    body = {} if detail is None else {'detail': detail}
    answer = SimpleNamespace(status_code=status, json=lambda: body)
    if token is not None:
        answer.request = SimpleNamespace(headers={'Authorization': f'Token {token}'})
    return answer


@pytest.mark.parametrize('status, detail, flagged', [
    (401, 'Invalid token.', True),
    (401, None, True),
    (403, 'Invalid token.', True),
    (403, 'Your token is invalid, sorry.', False),  # only the exact "Invalid token." counts
    (403, 'You do not have permission to perform this action.', False),
    (403, None, False),
    (200, None, False),
])
def test_which_answers_set_the_auth_failed_flag(status, detail, flagged):
    api_auth.handle_auth_response(_response(status, detail))
    assert api_auth.is_auth_failed() is flagged


@pytest.mark.parametrize('status, detail', [(401, 'Invalid token.'), (403, 'Invalid token.')])
def test_the_refused_call_itself_answers_auth_failed(mocker, status, detail):
    mocker.patch('sethlans_worker_agent.api_extras.get_session').return_value.request.return_value = _response(
        status, detail)
    assert api_extras.get_job_assignment(4) == (api_extras.AUTH_FAILED_STATUS, None)


def test_a_plain_403_or_a_network_failure_is_not_an_auth_failure(mocker):
    mocker.patch('sethlans_worker_agent.api_extras.get_session').return_value.request.return_value = _response(
        403, 'Not yours.')
    assert api_extras.get_job_assignment(4) is None


def test_blender_stops_silently_on_auth_failure(mocker, caplog):
    """WM-PA-5: the same stop as a take-back (``NOT_ASSIGNED``), nothing reported."""
    process = mocker.Mock(pid=77)
    process.poll.return_value = None
    terminate = mocker.patch('sethlans_worker_agent.blender_stop.terminate_process_tree')
    mocker.patch('sethlans_worker_agent.api_extras.get_job_assignment',
                 return_value=(api_extras.AUTH_FAILED_STATUS, None))
    mocker.patch.object(system_monitor, 'WORKER_ID', 3)
    job = {}

    assert blender_stop.check_manager(9, process, job) == blender_stop.NOT_ASSIGNED

    terminate.assert_called_once_with(77, 9)
    assert job[blender_stop.STOPPED_KEY] == blender_stop.NOT_ASSIGNED
    assert 'refused this worker' in caplog.text


@pytest.fixture
def tokens(mocker):
    """The token in use is ``old``; versions are ready so only the auth gate can stop polling."""
    mocker.patch.object(config, 'API_TOKEN', 'old')
    mocker.patch.object(system_monitor, 'are_versions_ready', return_value=True)


def test_a_refused_token_still_in_use_stops_polling_and_work(tokens):
    """WM-PA-5: the plain case."""
    api_auth.handle_auth_response(_response(401, 'Invalid token.', token='old'))
    assert api_auth.is_auth_failed() is True
    assert agent_loop._should_skip_polling(None) == config.HEARTBEAT_INTERVAL_SECONDS
    assert api_extras.get_job_assignment(4) == (api_extras.AUTH_FAILED_STATUS, None)


def test_a_heartbeat_401_that_kept_a_newer_token_leaves_the_worker_working(tokens, mocker):
    """WM-PA-5: token_drop keeps the newer saved token (ConfigChangedError); the flag does not apply to it."""
    mocker.patch.object(config_store, 'set_many',
                        side_effect=config_store.ConfigChangedError('manager.api_token', 'new'))
    retry = mocker.Mock(return_value=_response(401, 'Invalid token.', token='old'))

    assert api_auth.send_authenticated_heartbeat(retry, {}) is None

    assert config.API_TOKEN == 'new'
    assert api_auth.is_auth_failed() is False
    assert agent_loop._should_skip_polling(None) is None


def test_an_old_token_answering_401_after_a_new_one_is_live_does_not_stop_work(tokens, mocker):
    """WM-PA-5: an in-flight request with the old token answers late."""
    mocker.patch.object(config, 'API_TOKEN', 'new')
    api_auth.handle_auth_response(_response(401, 'Invalid token.', token='old'))
    assert api_auth.is_auth_failed() is False
    assert agent_loop._should_skip_polling(None) is None


def test_a_dropped_token_counts_as_refused(tokens):
    """WM-PA-5: with the token gone (empty) the flag applies until a new one is loaded."""
    api_auth.handle_auth_response(_response(401, token='old'))
    config.API_TOKEN = ''
    assert api_auth.is_auth_failed() is True


def test_the_unreal_watcher_gets_auth_failed_from_the_real_assignment_call_without_a_request(mocker):
    """WM-PA-5: real ``get_job_assignment`` with the flag set makes no request; the cause is ``reassigned``."""
    session = mocker.patch('sethlans_worker_agent.api_extras.get_session')
    api_auth.handle_auth_response(_response(401))
    cause = CancelCause()
    watcher = CancelWatcher(5, cause, get_assignment=api_extras.get_job_assignment, worker_id=3,
                            shutdown_event=None, poll_seconds=0)

    watcher._check_once()

    session.assert_not_called()
    assert cause.cause == 'reassigned'
