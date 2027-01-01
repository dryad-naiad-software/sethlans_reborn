# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Where the worker's identity meets the heartbeat, the token drop and the yield event.

WM-ID-4 and WM-NM-5/6 (the heartbeat carries and reads the identity), WM-PA-5 (only a heartbeat 401 drops the
token), WM-NM-1 (the yield event goes to the uuid's route). The parts themselves are tested in ``identity/``.
"""
import pytest

from sethlans_worker_agent import api_auth, api_handler, job_report, system_monitor
from sethlans_worker_agent.identity import snapshot

UUID = "3f2b8c1e-5d4a-4e6f-9a7b-1c2d3e4f5a6b"


@pytest.fixture
def monitor(mocker):
    """``system_monitor`` with everything but the identity calls replaced; returns the identity mock."""
    saved = system_monitor.WORKER_ID, system_monitor._versions_ready
    mocker.patch('sethlans_worker_agent.config.API_TOKEN', 'tok')
    mocker.patch.object(system_monitor, 'get_system_info', return_value={'hostname': 'w1', 'os': 'x'})
    mocker.patch.object(system_monitor, '_get_ui_url', return_value=None)
    mocker.patch.object(system_monitor, '_get_ui_cert_fingerprint', return_value='')
    mocker.patch.object(system_monitor, '_add_unreal_payload')
    mocker.patch.object(system_monitor, '_add_active_job_ids')
    mocker.patch.object(system_monitor.card_payload, 'add_to')
    mocker.patch.object(system_monitor.card_choice, 'apply_manager_dismissals')
    mocker.patch.object(system_monitor.card_remote, 'handle_response')
    mocker.patch.object(system_monitor.version_sync, 'sync_versions', return_value=True)
    answer = {'id': 11, 'uuid': UUID, 'name': 'Studio'}
    mocker.patch.object(system_monitor.api_handler, 'send_authenticated_heartbeat', return_value=answer)
    identity = mocker.patch.object(system_monitor, "heartbeat_hooks")
    identity.answer = answer
    yield identity
    system_monitor.WORKER_ID, system_monitor._versions_ready = saved


def test_registration_sends_the_machine_id_and_reads_the_answer(monitor):
    """WM-ID-4, WM-NM-1: the registration heartbeat asks for the machine id to be sent; its answer is read."""
    assert system_monitor.register_with_manager() == 11
    payload = system_monitor.api_handler.send_authenticated_heartbeat.call_args.args[0]
    monitor.add_to.assert_called_once_with(payload, registration=True)
    monitor.handle_answer.assert_called_once_with(monitor.answer)


def test_a_periodic_heartbeat_carries_the_request_and_reads_the_answer(monitor):
    """WM-NM-5, WM-NM-6: later heartbeats send only the pending name request, and the answer's name and result are read."""
    system_monitor.WORKER_ID = 11
    system_monitor.send_heartbeat()
    payload = system_monitor.api_handler.send_authenticated_heartbeat.call_args.args[0]
    monitor.add_to.assert_called_once_with(payload)
    monitor.handle_answer.assert_called_once_with(monitor.answer)


@pytest.mark.parametrize("status, dropped", [(401, True), (403, False), (500, False)])
def test_only_a_heartbeat_401_drops_the_token(mocker, status, dropped):
    """WM-PA-5, WM-ID-4: a heartbeat 401 drops the token that was sent; the 403 "re-enroll" and errors never do."""
    mocker.patch('sethlans_worker_agent.config.API_TOKEN', 'sent-token')
    drop = mocker.patch.object(api_auth.token_drop, 'drop_failed_token')
    response = mocker.Mock(status_code=status)
    response.json.return_value = {}
    api_auth.send_authenticated_heartbeat(mocker.Mock(return_value=response), {})
    assert drop.call_args_list == ([mocker.call('sent-token')] if dropped else [])


def test_a_job_endpoint_401_never_drops_the_token(mocker):
    """WM-PA-5: auth failures on job endpoints stop polling but keep the saved token."""
    drop = mocker.patch.object(api_auth.token_drop, 'drop_failed_token')
    assert api_auth.handle_auth_response(mocker.Mock(status_code=401)) is True
    drop.assert_not_called()


def test_the_yield_event_goes_to_the_uuid_route(mocker):
    """WM-NM-1: POST heartbeat/<worker_uuid>/yield-event/ with the event's body."""
    mocker.patch('sethlans_worker_agent.config.MANAGER_API_URL', 'https://m:8080/api/')
    retry = mocker.patch.object(api_handler, '_retry_request', return_value=mocker.Mock(status_code=201))
    assert api_handler.post_yield_event(UUID, 'user_input', 'aborted', 0.5, job_id=9) is True
    assert retry.call_args.args[:2] == ('post', f'https://m:8080/api/heartbeat/{UUID}/yield-event/')
    assert retry.call_args.kwargs['json'] == {'reason': 'user_input', 'grace_outcome': 'aborted',
                                              'progress_at_yield': 0.5, 'job': 9}


@pytest.mark.parametrize("stored, registered, posted", [(UUID, 11, True), (None, 11, False), (UUID, None, False)],
                         ids=["known", "no-uuid", "not-registered"])
def test_the_yield_report_uses_the_stored_uuid(mocker, stored, registered, posted):
    """WM-NM-1: the report names the worker by its stored, shape-checked uuid; without one it posts nothing."""
    mocker.patch.object(system_monitor, 'WORKER_ID', registered)
    mocker.patch.object(snapshot, 'stored_worker_uuid', return_value=stored)
    post = mocker.patch.object(api_handler, 'post_yield_event')
    mocker.patch.object(api_handler, 'post_yield_requeue')
    mocker.patch('sethlans_worker_agent.idle_detection.set_yield_cooldown')
    monitor = mocker.Mock()
    monitor.get_reason.return_value = mocker.Mock(reason='user_input', progress=0.25)
    job_report._handle_yield_outcome({'id': 9}, monitor, 'finished', None)
    assert post.call_args_list == ([mocker.call(worker_uuid=UUID, reason='user_input', grace_outcome='finished',
                                                progress_at_yield=0.25, job_id=9)] if posted else [])
