# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A worker page front end (Caddy) that fails for good while a job renders (#700).

``agent.main`` runs its main loop and the real shutdown sequence with a fake supervisor; nothing renders.
"""
import threading

import pytest

from sethlans_worker_agent import agent, agent_shutdown, enrollment_start, ui_password_env, worker_pause

REASON = "The worker's HTTPS front end (Caddy) stopped."
FAR = 5  # only a job that is never asked to stop waits this long


@pytest.fixture
def worker(mocker, monkeypatch):
    """An enrolled worker at its main loop, its front end failed for good. Returns the mocks."""
    stop = threading.Event()
    monkeypatch.setattr(agent, '_shutdown_event', stop)
    monkeypatch.setattr(agent_shutdown, '_shutdown_event', stop)
    monkeypatch.setattr(agent_shutdown, 'SHUTDOWN_TIMEOUT_SECONDS', FAR)
    monkeypatch.setattr(agent_shutdown, '_active_threads', [])
    for target, name in ((agent, 'configure_logging'), (ui_password_env, 'apply_or_exit'), (worker_pause, 'restore'),
                         (enrollment_start, 'take_key'), (agent.signal, 'signal'), (agent.stop_watch, 'start'),
                         (agent.launcher_watch, 'start')):
        mocker.patch.object(target, name)
    for name in ('idle_detection.session_win32.start_session_monitor', 'unreal_bridge.startup', 'scene_cache.startup',
                 'blender_install.sweep_staging', 'job_output_sweep.sweep_output_dir'):
        mocker.patch(f'sethlans_worker_agent.{name}')
    mocker.patch.object(agent, '_run_setup_phase', return_value=True)
    mocks = mocker.Mock(stop=stop)
    mocks.supervisor.error_event.is_set.return_value = True
    monkeypatch.setattr(agent_shutdown, '_caddy_supervisor', mocks.supervisor)
    mocks.report = mocker.patch.object(agent.start_failure, 'report')
    mocks.stop_server = mocker.patch.object(agent_shutdown, 'stop_server')
    yield mocks
    stop.set()  # lets a job that was never asked end


def test_a_running_job_is_asked_to_stop_and_ends_before_the_worker(worker):
    """#700: the job hands itself back while the worker still waits for it; the exit code and reason stay."""
    handed_back = threading.Event()
    job = threading.Thread(target=lambda: worker.stop.wait() and handed_back.set(), name='job-1')
    job.start()
    agent_shutdown._active_threads.append(job)

    with pytest.raises(SystemExit) as caught:
        agent.main([])

    assert handed_back.is_set() and not job.is_alive()
    assert caught.value.code == 1
    worker.report.assert_called_once_with(REASON)
    worker.supervisor.stop.assert_called_once_with()
    worker.stop_server.assert_called_once_with()


def test_a_shutdown_step_that_fails_does_not_make_it_a_requested_stop(worker):
    """#700: with the shutdown requested, the main loop must not end quietly: exit 0 tells the launcher that
    the worker was asked to stop, and it would not be restarted."""
    worker.supervisor.stop.side_effect = [OSError('refused'), None]

    with pytest.raises(SystemExit) as caught:
        agent.main([])

    assert caught.value.code == 1
    worker.report.assert_called_once_with(REASON)
