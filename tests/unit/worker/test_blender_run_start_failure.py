# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for ``blender_run.run_process``: a failure after the start stops Blender (#610)."""
from unittest.mock import MagicMock

import psutil
import pytest

from sethlans_worker_agent import blender_run


@pytest.fixture
def launch(mocker):
    process = MagicMock(pid=4321)
    process.poll.return_value = None
    mocker.patch.object(blender_run.blender_process, 'popen', return_value=process)
    mocker.patch.object(blender_run.env_cleanup, 'clean_env_for_blender', return_value=None)
    return process, mocker.patch.object(blender_run, 'terminate_process_tree')


def _run(factory):
    return blender_run.run_process(
        ['blender'], 'scene.blend', {'id': 9}, yield_monitor_factory=factory, manual_stop_event=None,
        shutdown_event=None, resolved_output_pattern='out_####', temp_script_path=None)


@pytest.mark.parametrize('stop_error', [None, psutil.AccessDenied()])
def test_failure_after_the_start_stops_the_process(launch, stop_error):
    """#610: an error once Blender runs ends it; a refused stop is logged, not raised."""
    process, terminate = launch
    terminate.side_effect = stop_error

    outcome = _run(MagicMock(side_effect=RuntimeError('monitor')))

    terminate.assert_called_once_with(4321, 9)
    assert outcome.return_code == -1
    assert 'monitor' in outcome.error_message
