# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The one ``[ERROR]`` line a worker prints before a fatal start-up exit (#489, FR-LN-6).

The launcher shows the last ``[ERROR]`` line of ``worker-start.log`` as the reason the worker
stopped, on an unauthenticated health answer too: fixed texts, never a key or password.
"""
import runpy
import sys
from pathlib import Path

import pytest

from sethlans_worker_agent import agent, agent_shutdown, enrollment_start, start_failure, tls_setup
from sethlans_worker_agent import ui_password_env as env_pw
from shared.cert_utils import CertificateError

RUN_WORKER = Path(__file__).resolve().parents[3] / 'worker' / 'run_worker.py'
TLS = "The worker's TLS certificate could not be set up."
PASSWORD = 'The worker page password from the environment cannot be used.'
ENROLL = 'The worker could not enroll with the manager.'
CADDY = "The worker's HTTPS front end (Caddy) stopped."


def _error_lines(capsys):
    captured = capsys.readouterr()
    assert captured.out == ''
    return captured.err.splitlines()


@pytest.mark.parametrize('reason, line', [
    pytest.param('two\nlines\r\nhere', '[ERROR] two lines here', id='newlines-flattened'),
])
def test_report_prints_one_error_line_to_stderr(capsys, reason, line):
    """#489: one ``[ERROR] <reason>`` line on stderr, nothing on stdout."""
    start_failure.report(reason)

    assert _error_lines(capsys) == [line]


def test_tls_failure_prints_its_reason_and_exits_1(mocker, capsys):
    """#489: a TLS certificate error exits 1 after its fixed line (the CRITICAL log keeps the detail)."""
    mocker.patch.object(tls_setup, 'setup_certificates', side_effect=CertificateError('secret-detail'))

    with pytest.raises(SystemExit) as caught:
        agent._run_setup_phase()

    assert caught.value.code == 1
    assert _error_lines(capsys) == [f'[ERROR] {TLS}']


def test_enrollment_failure_prints_its_reason_and_exits_with_the_code(mocker, capsys):
    """#489: enrollment ending with a failure code exits with it after its fixed line, never the key."""
    mocker.patch.object(tls_setup, 'setup_certificates', return_value=('c', 'k', 'f'))
    mocker.patch.object(agent, 'start_server')
    mocker.patch('sethlans_worker_agent.agent_caddy.build_caddy_supervisor')
    mocker.patch.object(agent_shutdown, 'set_caddy_supervisor')
    mocker.patch.object(enrollment_start, 'wait_until_enrolled', return_value=enrollment_start.ENROLL_FAILED)

    with pytest.raises(SystemExit) as caught:
        agent._run_setup_phase()

    assert caught.value.code == enrollment_start.ENROLL_FAILED
    assert _error_lines(capsys) == [f'[ERROR] {ENROLL}']


def test_password_failure_prints_its_reason_without_the_password(mocker, capsys):
    """#489: an unusable page password exits 5 after its fixed line; the value is never printed."""
    mocker.patch.object(env_pw, 'apply_from_env', side_effect=env_pw.UiPasswordEnvError('bad Secret-7e8f'))

    with pytest.raises(SystemExit) as caught:
        env_pw.apply_or_exit({env_pw.PASSWORD_ENV: 'Secret-7e8f'})

    assert caught.value.code == env_pw.UI_PASSWORD_FAILED
    lines = _error_lines(capsys)
    assert lines == [f'[ERROR] {PASSWORD}']
    assert 'Secret-7e8f' not in ''.join(lines)


def test_caddy_failure_prints_its_reason_and_exits_1(mocker, capsys):
    """#489: a failed Caddy supervision exits 1 after its fixed line."""
    mocker.patch.object(agent, 'configure_logging')
    mocker.patch.object(env_pw, 'apply_or_exit')
    mocker.patch.object(enrollment_start, 'take_key')
    mocker.patch.object(agent.signal, 'signal')
    mocker.patch('sethlans_worker_agent.idle_detection.session_win32.start_session_monitor')
    mocker.patch.object(agent, '_run_setup_phase', return_value=True)
    mocker.patch('sethlans_worker_agent.unreal_bridge.startup')
    mocker.patch('sethlans_worker_agent.scene_cache.startup')
    sweep = mocker.patch('sethlans_worker_agent.blender_install.sweep_staging')  # never the real Blender folder
    mocker.patch('sethlans_worker_agent.job_output_sweep.sweep_output_dir')  # never the real output folder
    mocker.patch.object(agent, '_graceful_shutdown')
    mocker.patch.object(agent_shutdown, 'request_shutdown')  # never the event the other tests share
    supervisor = mocker.Mock()
    supervisor.error_event.is_set.return_value = True
    mocker.patch.object(agent_shutdown, '_caddy_supervisor', supervisor)
    mocker.patch.object(agent._shutdown_event, 'is_set', return_value=False)

    with pytest.raises(SystemExit) as caught:
        agent.main(['--loglevel', 'INFO'])

    assert caught.value.code == 1
    assert _error_lines(capsys) == [f'[ERROR] {CADDY}']
    sweep.assert_called_once_with()  # #324: the leftover Blender folders are swept once, at start


@pytest.fixture
def run_entry(mocker, monkeypatch):
    """Run ``worker/run_worker.py`` as ``__main__`` with ``agent.main`` replaced."""
    monkeypatch.setattr(sys, 'argv', ['run_worker.py'])
    mocker.patch('shared.default_owner.use_token_user_as_default_owner')
    return lambda side_effect: (
        mocker.patch.object(agent, 'main', side_effect=side_effect),
        runpy.run_path(str(RUN_WORKER), run_name='__main__'))


def test_an_unexpected_exception_prints_its_type_last_and_exits_1(run_entry, capsys):
    """#489: an exception escaping ``main()`` prints its traceback, then one line naming its type
    (never its message) as the LAST stderr line, and exits 1."""
    with pytest.raises(SystemExit) as caught:
        run_entry(ValueError('Secret-7e8f\n[ERROR] forged'))

    assert caught.value.code == 1
    lines = _error_lines(capsys)
    assert lines[-1] == '[ERROR] The worker stopped: ValueError.'
    assert 'Traceback' in lines[0]


@pytest.mark.parametrize('side_effect, code', [(None, None), (SystemExit(6), 6), (ValueError('x'), 1)],
                         ids=['normal-end', 'exit', 'crash'])
def test_every_end_of_the_worker_clears_what_is_below(run_entry, mocker, side_effect, code):
    """#610: ``launcher_watch.finish`` runs once however ``main()`` ends."""
    finish = mocker.patch('shared.launcher_watch.finish')

    if code is None:
        run_entry(side_effect)
    else:
        with pytest.raises(SystemExit) as caught:
            run_entry(side_effect)
        assert caught.value.code == code

    finish.assert_called_once_with()


def test_an_import_failure_is_a_reported_start_failure(run_entry, monkeypatch, capsys):
    """#489: the agent module failing to import (a frozen build missing a module) is reported too."""
    monkeypatch.setitem(sys.modules, 'sethlans_worker_agent.agent', None)

    with pytest.raises(SystemExit):
        run_entry(None)

    assert _error_lines(capsys)[-1] == '[ERROR] The worker stopped: ModuleNotFoundError.'


def test_exit_is_left_alone(run_entry, capsys):
    """#489: ``SystemExit`` passes through without a line of its own."""
    with pytest.raises(SystemExit) as caught:
        run_entry(SystemExit(4))

    assert caught.value.code == 4
    assert _error_lines(capsys) == []
