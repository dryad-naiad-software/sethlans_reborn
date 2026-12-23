# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for ``blender_run.run_process``: a failure after the start stops Blender (#610)."""
import subprocess
from unittest.mock import MagicMock

import pytest

from sethlans_worker_agent import blender_run


@pytest.fixture
def launch(mocker):
    process = MagicMock(pid=4321)
    process.poll.return_value = None
    mocker.patch.object(blender_run.blender_process, 'popen', return_value=process)
    mocker.patch.object(blender_run.env_cleanup, 'clean_env_for_blender', return_value=None)
    return process, mocker.patch.object(blender_run, 'terminate_process_tree')


def _run(factory, reservation):
    return blender_run.run_process(
        ['blender'], 'scene.blend', {'id': 9, '_renderer_reservation': reservation}, yield_monitor_factory=factory,
        manual_stop_event=None, shutdown_event=None, resolved_output_pattern='out_####', temp_script_path=None)


@pytest.mark.parametrize('poll_error, stop_error, wait_error', [
    (None, None, subprocess.TimeoutExpired('blender', 10)),
    (None, OSError(), subprocess.TimeoutExpired('blender', 10)),  # the stop is refused by the OS
    (None, OSError(), OSError()),  # and so is the wait
    (OSError(), None, OSError()),  # its state cannot be read
])
def test_failure_after_the_start_stops_the_process_and_holds_its_slot(launch, poll_error, stop_error, wait_error):
    """#610: an error once Blender runs ends it; one that may still live keeps its card slot."""
    process, terminate = launch
    process.poll.side_effect = poll_error
    terminate.side_effect = stop_error
    process.wait.side_effect = wait_error
    reservation = MagicMock()

    outcome = _run(MagicMock(side_effect=RuntimeError('monitor')), reservation)

    terminate.assert_called_once_with(4321, 9)
    process.wait.assert_called_once_with(timeout=blender_run.blender_stop.STOP_WAIT_SECONDS)
    reservation.retain_until_restart.assert_called_once_with()
    assert outcome.return_code == -1
    assert 'monitor' in outcome.error_message


@pytest.mark.parametrize('exit_code, stops', [(None, 1), (0, 0)], ids=['stop-works', 'already-exited'])
def test_failure_after_the_start_leaves_the_slot_freed(launch, exit_code, stops):
    """#610: a Blender that is gone keeps no card slot; one already exited is not stopped again."""
    process, terminate = launch
    process.poll.return_value = exit_code
    process.wait.return_value = 0
    reservation = MagicMock()

    outcome = _run(MagicMock(side_effect=RuntimeError('monitor')), reservation)

    assert terminate.call_count == stops
    reservation.retain_until_restart.assert_not_called()
    assert outcome.return_code == -1
    assert 'monitor' in outcome.error_message
