# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""WM-PA-6 (Rename control) and the worker page status fields of WM-PA-2/4/6."""
import importlib
import json

import pytest

from sethlans_worker_agent import config_store, hardware_detection, manager_state, system_monitor
from sethlans_worker_agent.identity import heartbeat as identity_heartbeat
from sethlans_worker_agent.identity import verify_code
from sethlans_worker_agent.web_ui import status, worker_view
from sethlans_worker_agent.web_ui import wsgi_app as wsgi_app_module
from shared.worker_names import NAME_RULE_MESSAGE
from tests.unit.worker._wsgi_helpers import StartResponseRecorder, drain, make_environ


def _rename(headers, body):
    rec = StartResponseRecorder()
    answer = drain(wsgi_app_module.app(make_environ('/api/control/rename', method='POST', body=body,
                                                    headers=headers), rec))
    return rec.status_code, json.loads(answer)


def _json(value):
    return json.dumps(value).encode()


def test_rename_saves_a_name_request(fresh_shutdown_event, bearer_header):
    status, answer = _rename(bearer_header, _json({'name': '  Studio   Render 1 '}))
    assert (status, answer) == (200, {'status': 'ok', 'name': 'Studio Render 1', 'seq': 1})
    assert config_store.get('name_request') == {'seq': 1, 'name': 'Studio Render 1'}
    assert worker_view.fields()['renaming_to'] == 'Studio Render 1'


@pytest.mark.parametrize('body', [b'', b'not json', _json([]), _json({}), _json({'name': 5}), _json({'name': None}),
                                  _json({'name': ['a']})])
def test_rename_without_a_text_name_is_400_before_the_rule(fresh_shutdown_event, bearer_header, body):
    status, answer = _rename(bearer_header, body)
    assert status == 400 and 'text name' in answer['error']
    assert config_store.get('name_request') is None


@pytest.mark.parametrize('name', ['', '   ', '...', 'bad/name', 'x' * 64])
def test_rename_with_a_bad_name_gives_the_rule_message(fresh_shutdown_event, bearer_header, name):
    status, answer = _rename(bearer_header, _json({'name': name}))
    assert (status, answer) == (400, {'error': NAME_RULE_MESSAGE})
    assert config_store.get('name_request') is None


def test_rename_needs_the_page_password(fresh_shutdown_event, bearer_header):
    status, _answer = _rename({'Authorization': 'Bearer wrong-password'}, _json({'name': 'Fine'}))
    assert status == 401 and config_store.get('name_request') is None


def test_rename_answers_503_when_the_request_cannot_be_saved(fresh_shutdown_event, bearer_header, mocker):
    mocker.patch.object(config_store, 'set_many', side_effect=OSError('read-only'))
    status, answer = _rename(bearer_header, _json({'name': 'Fine'}))
    assert status == 503 and 'could not be saved' in answer['error']


def test_status_fields_before_any_answer():
    assert worker_view.fields() == {
        'worker_name': None, 'renaming_to': None, 'name_result': None,
        'manager_state': 'unknown', 'manager_state_text': None, 'verify_code': None,
    }


def test_status_shows_name_result_and_the_verify_code_only_while_pending():
    config_store.set_many([('worker_name', 'Render 7'), ('manager.api_token', 'tok'), ('manager.manager_id', 'm' * 8)])
    identity_heartbeat.handle_answer({'approval': 'pending', 'name_request_result': {'seq': 4, 'result': 'taken'}})

    shown = worker_view.fields()

    assert shown['worker_name'] == 'Render 7' and 'hold' not in shown  # the anonymous status never shows the hold
    assert shown['name_result'] == {'seq': 4, 'result': 'taken'}
    assert shown['manager_state'] == 'pending' and shown['manager_state_text'].startswith('Waiting for approval')
    assert shown['verify_code'] == verify_code.verify_code_for('tok', 'm' * 8)

    manager_state.set_state('accepted')
    assert worker_view.fields()['verify_code'] is None


@pytest.mark.parametrize(('cached', 'known'), [(None, False), ([], True)])
def test_status_says_whether_the_gpus_are_known(monkeypatch, mocker, cached, known):
    """#708: an empty list alone does not tell "none found" from "no detection finished yet"."""
    monkeypatch.setattr(hardware_detection, '_gpu_details_cache', cached)
    mocker.patch.object(hardware_detection.tool_manager_instance, 'usable_blenders', return_value=[])

    hardware = status.get_status_snapshot()['hardware']

    assert (hardware['gpus'], hardware['gpus_known']) == ([], known)


def test_status_masks_the_last_output_line(monkeypatch, mocker):
    """#889: the status page of the worker needs no password, so a line of Blender names no account there."""
    monkeypatch.setattr(hardware_detection, '_gpu_details_cache', [])
    mocker.patch.object(hardware_detection.tool_manager_instance, 'usable_blenders', return_value=[])
    mocker.patch.object(status.job_processor, 'get_active_jobs_snapshot', return_value={1: {'job_id': 1}, 2: {'job_id': 2}})
    mocker.patch.object(status.blender_executor, 'get_last_output_line', side_effect=['Saved: /home/ann/a.png', None])
    lines = [job['last_output_line'] for job in status.get_status_snapshot()['active_jobs']]
    assert lines == ['Saved: /home/[redacted]/a.png', None]


def test_status_carries_the_setting_that_keeps_unreal_off(monkeypatch, mocker):
    """#754 (UL-CARD-6): the page names it; a failing note is an empty one."""
    monkeypatch.setattr(hardware_detection, '_gpu_details_cache', [])
    mocker.patch.object(hardware_detection.tool_manager_instance, 'usable_blenders', return_value=[])
    note = mocker.patch('sethlans_worker_agent.unreal_executor.system_gate.refused_setting', return_value='Remove it.')
    assert status.get_status_snapshot()['unreal_setting_note'] == 'Remove it.'
    note.side_effect = RuntimeError
    assert status.get_status_snapshot()['unreal_setting_note'] == ''


def test_status_carries_the_note_about_the_unreal_share(monkeypatch, mocker):
    """#750 (UL-SH-4): the page says why the project share cannot be used; a failing note is an empty one."""
    monkeypatch.setattr(hardware_detection, '_gpu_details_cache', [])
    mocker.patch.object(hardware_detection.tool_manager_instance, 'usable_blenders', return_value=[])
    note = mocker.patch('sethlans_worker_agent.unreal_share.page_note', return_value='Mount it.')
    assert status.get_status_snapshot()['unreal_share_note'] == 'Mount it.'
    note.side_effect = RuntimeError
    assert status.get_status_snapshot()['unreal_share_note'] == ''


def test_status_carries_what_else_the_page_says_about_unreal(monkeypatch, mocker):
    """UL-ENG-2: as the Unreal code gives it."""
    monkeypatch.setattr(hardware_detection, '_gpu_details_cache', [])
    mocker.patch.object(hardware_detection.tool_manager_instance, 'usable_blenders', return_value=[])
    importlib.import_module('sethlans_worker_agent.unreal_executor.capabilities')  # as the first heartbeat does
    notes = [{'level': 'warn', 'text': 'Unreal is off.'}]
    mocker.patch('sethlans_worker_agent.unreal_executor.page_notes.notes', return_value=notes)
    assert status.get_status_snapshot()['unreal_notes'] == notes


@pytest.mark.parametrize('answered', [None, False])
def test_status_says_whether_the_manager_answers(mocker, answered):
    """#884: the page says when the manager cannot be reached; before the first heartbeat it is not known."""
    mocker.patch.object(system_monitor, '_last_heartbeat_answered', answered)
    mocker.patch.object(hardware_detection.tool_manager_instance, 'usable_blenders', return_value=[])
    mocker.patch.object(hardware_detection, '_gpu_details_cache', [])

    assert status.get_status_snapshot()['worker']['manager_answers'] is answered
