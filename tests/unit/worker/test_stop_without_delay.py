# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A worker that shuts down hands its Blender job back without waiting (issue #690).

At the end of a Windows session there are only seconds for it: the 2 s pauses end at once and the
yield monitor is not joined. The scene's side is in ``scene_cache/test_scope.py``.
"""
import threading
import time

import pytest

from sethlans_worker_agent import blender_executor, blender_run, blender_stop, blender_yield
from sethlans_worker_agent.idle_detection.yield_monitor import YieldMonitor
from tests.unit.worker import test_blender_executor_gpu_check as _gpu_check

executor_env = _gpu_check.executor_env
PAUSE = 30  # far longer than any test may take: only a pause that is cut short passes
AT_ONCE = 5


class _Blender:
    """Runs until ``terminate_process_tree`` is called on it."""
    pid = 4242

    def __init__(self, mocker, *modules):
        self.code = None
        for module in modules:
            mocker.patch.object(module, 'terminate_process_tree', side_effect=lambda pid, job_id: self._end())

    def _end(self):
        self.code = 1

    def poll(self):
        return self.code


def _stops():
    """``(id, the stop event the render gets, the worker's shutdown event)``."""
    plain, behind = threading.Event(), threading.Event()
    return [('event', plain, plain), ('job-stop', blender_stop.JobStop(behind, threading.Event()), behind)]


@pytest.mark.parametrize('stop, shutdown', [s[1:] for s in _stops()], ids=[s[0] for s in _stops()])
def test_a_shutdown_ends_the_pause_between_two_polls(mocker, stop, shutdown):
    """#690: it arrives right after the render was found to be still ours."""
    shutdown.clear()
    mocker.patch.object(blender_yield, 'POLL_SECONDS', PAUSE)
    mocker.patch.object(blender_stop, 'check_manager', side_effect=lambda *_a: shutdown.set())
    process, job = _Blender(mocker, blender_stop), {}
    started = time.monotonic()

    blender_run._watch(process, 1, job, 'CYCLES', None, blender_run.RunOutcome(), None, stop)

    assert time.monotonic() - started < AT_ONCE
    assert process.code == 1 and job[blender_stop.STOPPED_KEY] == blender_stop.WORKER_SHUTDOWN


@pytest.mark.parametrize('stop, shutdown', [s[1:] for s in _stops()], ids=[s[0] for s in _stops()])
def test_a_shutdown_ends_the_grace_of_a_yield(mocker, stop, shutdown):
    """#690: the same pause, while Blender may still finish its frame for the artist."""
    shutdown.clear()
    mocker.patch.object(blender_yield, 'POLL_SECONDS', PAUSE)
    mocker.patch.object(blender_yield.api_handler, 'get_job_status', side_effect=lambda _id: shutdown.set())
    process = _Blender(mocker, blender_yield)
    started = time.monotonic()

    outcome = blender_yield.handle_yield(process, 1, 'BLENDER_EEVEE', mocker.Mock(), threading.Event(), stop)

    assert time.monotonic() - started < AT_ONCE
    assert outcome == (True, 'aborted') and process.code == 1


def test_without_a_stop_event_the_polls_go_on(mocker):
    """#690: a caller that passes none keeps the plain pause."""
    sleep = mocker.patch.object(blender_yield.time, 'sleep')
    process = _Blender(mocker, blender_stop)
    process.poll = mocker.Mock(side_effect=[None, None, 0])
    mocker.patch.object(blender_stop, 'check_manager', return_value=None)

    blender_run._watch(process, 1, {}, 'CYCLES', None, blender_run.RunOutcome(), None, None)

    assert [call.args for call in sleep.call_args_list] == [(2,), (2,)]


@pytest.mark.parametrize('stopped', [True, False])
def test_only_a_stopped_render_does_not_wait_for_the_yield_monitor(mocker, executor_env, stopped):
    """#690: the monitor's last look at the machine can take seconds; other endings still join it."""
    process = _gpu_check._fake_process(mocker, 0, [])
    if stopped:
        mocker.patch.object(blender_run, '_watch', side_effect=lambda _p, _id, job, *_a: job.update(
            {blender_stop.STOPPED_KEY: blender_stop.WORKER_SHUTDOWN}))
    executor_env['popen'].return_value = process
    monitor = mocker.Mock(yield_event=threading.Event())

    blender_executor.execute_blender_job(dict(_gpu_check._gpu_job(), render_device='CPU'),
                                         yield_monitor_factory=lambda _pid: monitor, shutdown_event=threading.Event())

    monitor.stop.assert_called_once_with(wait=not stopped)


@pytest.mark.parametrize('wait', [True, False])
def test_the_yield_monitor_can_be_told_to_stop_without_a_join(mocker, wait):
    """#690: its thread is told to end either way."""
    monitor = YieldMonitor(blender_pid=1, job_id=1, render_engine='CYCLES', manual_stop_event=threading.Event(),
                           shutdown_event=threading.Event())
    monitor._thread = mocker.Mock()

    monitor.stop(wait=wait)

    assert monitor._stop_event.is_set() and monitor._thread.join.called is wait
