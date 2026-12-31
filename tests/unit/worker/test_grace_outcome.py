# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#268: what an exit or a stop during the yield grace window counts as."""
import threading
from unittest.mock import MagicMock

from sethlans_worker_agent.render_rules import RenderRules

MODULE = 'sethlans_worker_agent.blender_yield'


class TestGraceExitMustBeAFinishedFrame:
    """#268: an exit during the grace time is a finished frame only with exit code 0 and the output file."""

    def _run(self, mocker, exit_code, expected_output):
        mocker.patch('sethlans_worker_agent.idle_detection.progress_parser.parse_blender_progress', return_value=0.9)
        mocker.patch('sethlans_worker_agent.blender_executor.get_last_output_line', return_value="x")
        mocker.patch(f'{MODULE}.terminate_process_tree')
        process = MagicMock()
        process.poll.return_value = exit_code  # already exited when the yield is noticed
        from sethlans_worker_agent.blender_yield import handle_yield
        return handle_yield(process, 42, 'CYCLES', MagicMock(), threading.Event(), threading.Event(),
                            expected_output)[1]

    def test_exit_0_with_its_output_is_finished(self, mocker, tmp_path):
        out = tmp_path / 'f.png'
        out.write_bytes(b'png')
        assert self._run(mocker, 0, str(out)) == "finished"

    def test_non_zero_exit_is_handed_back(self, mocker, tmp_path):
        out = tmp_path / 'f.png'
        out.write_bytes(b'png')
        assert self._run(mocker, 1, str(out)) == "aborted"

    def test_missing_output_is_handed_back(self, mocker, tmp_path):
        assert self._run(mocker, 0, str(tmp_path / 'missing.png')) == "aborted"


def test_a_hardware_change_stop_during_the_grace_window_keeps_its_reason(mocker):
    """#268: the stop reason set on the job's stop event survives a stop that fires inside the grace window."""
    from sethlans_worker_agent import blender_run, blender_stop
    own = threading.Event()
    stop = blender_stop.JobStop(threading.Event(), own)
    process = MagicMock()
    process.poll.return_value = None

    def grace(*_args):
        own.set()  # the card stop arrives while the grace time runs
        return True, "aborted"
    mocker.patch.object(blender_run, 'handle_yield', side_effect=grace)
    mocker.patch.object(blender_stop, 'check_manager', return_value=None)
    yield_event = threading.Event()
    yield_event.set()
    job = {'id': 9}
    outcome = blender_run.RunOutcome()

    blender_run._watch(process, 9, job, 'CYCLES', yield_event, outcome, None, stop)

    assert job[blender_stop.STOPPED_KEY] == blender_stop.WORKER_HARDWARE_CHANGED


def _grace_watch(mocker, fire='own', refuse_with=None):
    """``_watch`` through the real ``handle_yield``; the stop arrives during the grace time.

    ``fire`` is the event set while the grace time runs (``'own'`` the job's card stop, ``'shutdown'`` the
    worker's); ``refuse_with`` makes the system refuse the process stop with that psutil error.
    """
    from sethlans_worker_agent import blender_run, blender_stop
    own, shutdown = threading.Event(), threading.Event()
    stop = blender_stop.JobStop(shutdown, own)
    mocker.patch('sethlans_worker_agent.idle_detection.progress_parser.parse_blender_progress', return_value=0.9)
    mocker.patch('sethlans_worker_agent.blender_executor.get_last_output_line', return_value="x")
    mocker.patch('sethlans_worker_agent.render_rules.current', return_value=RenderRules(grace_cap_seconds=5))
    mocker.patch.object(blender_stop, 'check_manager', return_value=None)
    if refuse_with is None:
        mocker.patch(f'{MODULE}.terminate_process_tree')
    else:
        mocker.patch(f'{MODULE}.psutil.Process', side_effect=refuse_with)
    event = own if fire == 'own' else shutdown
    mocker.patch(f'{MODULE}.should_abort', side_effect=lambda *_a: event.set() or True)
    process = MagicMock()
    process.poll.return_value = None
    yield_event = threading.Event()
    yield_event.set()
    job = {'id': 9}
    blender_run._watch(process, 9, job, 'CYCLES', yield_event, blender_run.RunOutcome(yield_monitor=MagicMock()),
                       None, stop)
    return job, stop


def test_a_refused_kill_in_the_grace_window_still_hands_the_job_back_with_its_reason(mocker):
    """#268: AccessDenied while stopping must not lose ``worker_hardware_changed``."""
    import psutil
    from sethlans_worker_agent import blender_stop
    job, _stop = _grace_watch(mocker, refuse_with=psutil.AccessDenied(pid=1))
    assert job[blender_stop.STOPPED_KEY] == blender_stop.WORKER_HARDWARE_CHANGED


def test_a_shutdown_in_the_grace_window_is_handed_back_once_through_the_report(mocker):
    """#268: the stop mark wins over the yield: one hand-back, no yield requeue."""
    from sethlans_worker_agent import blender_stop, job_processor, job_report
    from sethlans_worker_agent.executors.blender import BlenderExecutor
    from sethlans_worker_agent.executors.base import ExecutionContext
    job, _stop = _grace_watch(mocker, fire='shutdown')
    mocker.patch('sethlans_worker_agent.blender_executor.execute_blender_job',
                 return_value=(False, False, True, '', '', 'Job yielded to artist.', None, None, MagicMock(), 'aborted'))
    hand_back = mocker.patch('sethlans_worker_agent.blender_hand_back.hand_back')
    requeue = mocker.patch('sethlans_worker_agent.api_handler.post_yield_requeue')
    update = mocker.patch('sethlans_worker_agent.api_handler.update_job_status')

    result = BlenderExecutor().execute(job, ExecutionContext(None, None, None, None))
    job_report.report_result(job, result, job_processor)

    hand_back.assert_called_once_with(9, blender_stop.WORKER_SHUTDOWN)
    requeue.assert_not_called()
    update.assert_not_called()
