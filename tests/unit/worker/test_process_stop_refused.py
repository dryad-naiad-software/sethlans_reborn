# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#553: a refused stop of one process does not leave Blender running or turn a cancel into an error."""
import subprocess
import threading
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


def _thumbnail_wait(mocker, wait_after_stop):
    """A fake thumbnail process whose first wait times out, with the stop event already set."""
    mocker.patch('sethlans_worker_agent.blender_stop.terminate_process_tree')
    process = MagicMock()
    process.pid = 7
    process.wait.side_effect = [subprocess.TimeoutExpired('blender', 1), wait_after_stop]
    stop = threading.Event()
    stop.set()
    reservation = MagicMock()
    job = {'id': 5, '_renderer_reservation': reservation}
    return process, stop, job, reservation


def test_a_thumbnail_pass_stop_the_os_refuses_keeps_the_slot(mocker):
    """#554: the process outlives the stop: the thumbnail pass retains the slot instead of freeing it."""
    process, stop, job, reservation = _thumbnail_wait(mocker, subprocess.TimeoutExpired('blender', 10))

    assert blender_stop.wait_or_stop(process, stop, 5, job, poll_seconds=0) is None
    reservation.retain_until_restart.assert_called_once()


def test_a_thumbnail_pass_stop_that_ends_the_process_frees_the_slot(mocker):
    """#554: the process ends after the stop: nothing is retained."""
    process, stop, job, reservation = _thumbnail_wait(mocker, 1)

    assert blender_stop.wait_or_stop(process, stop, 5, job, poll_seconds=0) is None
    reservation.retain_until_restart.assert_not_called()


def test_a_thumbnail_pass_that_finishes_on_its_own_is_unchanged(mocker):
    """#554: normal completion returns the exit code and retains nothing."""
    process = MagicMock()
    process.wait.return_value = 0
    reservation = MagicMock()

    assert blender_stop.wait_or_stop(process, threading.Event(), 5, {'_renderer_reservation': reservation}) == 0
    reservation.retain_until_restart.assert_not_called()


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


def test_a_refused_thumbnail_stop_joins_the_pipe_readers_briefly(mocker, tmp_path):
    """#554: a process alive after the stop must not hold the shutdown for 10 s per pipe reader."""
    from sethlans_worker_agent import blender_thumbnail
    from tests.unit.worker import test_blender_executor_gpu_check as _gpu_check
    mocker.patch('sethlans_worker_agent.config.WORKER_TEMP_DIR', str(tmp_path / 'temp'))
    mocker.patch('sethlans_worker_agent.system_monitor.detect_gpu_devices', return_value=[])
    mocker.patch('sethlans_worker_agent.blender_thumbnail.wait_or_stop', return_value=None)
    process = MagicMock()
    process.poll.return_value = None
    mocker.patch('subprocess.Popen', return_value=process)
    joins = []
    mocker.patch('threading.Thread.start')
    mocker.patch('threading.Thread.join', side_effect=lambda self=None, timeout=None: joins.append(timeout))
    (tmp_path / 'out').mkdir()

    assert blender_thumbnail.render_exr_hdr_thumbnail(
        dict(_gpu_check._gpu_job(), render_device='CPU'), 'blender', str(tmp_path / 's.blend'), 1,
        str(tmp_path / 'out' / 'r_####.exr'), None, stop_event=threading.Event()) is None
    assert joins and all(t == 1 for t in joins)
