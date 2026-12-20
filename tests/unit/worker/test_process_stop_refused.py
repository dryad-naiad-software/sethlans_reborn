# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#553: a refused stop of one process does not leave Blender running or turn a cancel into an error."""
import subprocess
from unittest.mock import MagicMock

import psutil

from sethlans_worker_agent import blender_stop, blender_yield


def test_a_refused_child_does_not_keep_the_parent_from_being_signalled(mocker):
    """#553: AccessDenied on one child: the other child and the parent still get the signal."""
    refused, other, parent = MagicMock(), MagicMock(), MagicMock()
    refused.terminate.side_effect = psutil.AccessDenied(pid=2)
    parent.children.return_value = [refused, other]
    mocker.patch('sethlans_worker_agent.blender_yield.psutil.Process', return_value=parent)
    mocker.patch('sethlans_worker_agent.blender_yield.psutil.wait_procs', return_value=([parent], []))

    blender_yield.terminate_process_tree(1)

    other.terminate.assert_called_once()
    parent.terminate.assert_called_once()


def test_a_cancel_with_a_refused_stop_still_ends_canceled_and_keeps_the_slot(mocker):
    """#553: the refused stop does not escape ``check_manager``; the bounded wait still runs and retains the slot."""
    from sethlans_worker_agent import api_extras
    mocker.patch.object(api_extras, 'get_job_assignment', return_value=('CANCELED', 1))
    mocker.patch('sethlans_worker_agent.blender_yield.psutil.Process', side_effect=psutil.AccessDenied(pid=1))
    process = MagicMock()
    process.pid = 1
    process.poll.return_value = None
    process.wait.side_effect = subprocess.TimeoutExpired('blender', 10)
    reservation = MagicMock()
    job = {'id': 4, '_renderer_reservation': reservation}

    assert blender_stop.check_manager(4, process, job) == blender_stop.CANCELED
    assert blender_stop.wait_for_exit(process, 4, job, killed=True) == -1
    reservation.retain_until_restart.assert_called_once()
