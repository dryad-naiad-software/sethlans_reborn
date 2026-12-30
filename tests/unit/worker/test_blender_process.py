# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for ``blender_process``: a Blender must not outlive the worker (#610)."""
import re
import signal
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from sethlans_worker_agent import blender_process, parent_death

PACKAGE = Path(blender_process.__file__).parent


@pytest.fixture
def popen(mocker):
    process = MagicMock(pid=4321, _handle=88, args=['blender'])
    process.__enter__.return_value = process
    process.communicate.return_value = ('out', 'err')
    process.poll.return_value = 0
    return mocker.patch.object(blender_process.subprocess, 'Popen', return_value=process)


@pytest.fixture
def win_job(mocker):
    mocker.patch.object(blender_process, 'PLATFORM', 'win32')
    mocker.patch.object(blender_process, '_job', None)
    fake = mocker.patch.object(blender_process, 'win_job')
    fake.create_job.return_value = 7
    fake.assign_process.return_value = True
    return fake


def test_windows_every_blender_joins_the_one_job(win_job, popen):
    """#610: one kill-on-close job per worker, never closed; each Blender is assigned to it."""
    blender_process.popen(['blender'], creationflags=1)
    blender_process.popen(['blender'])

    win_job.create_job.assert_called_once_with()
    assert [c.args for c in win_job.assign_process.call_args_list] == [(7, popen.return_value)] * 2
    win_job.close_job.assert_not_called()
    assert popen.call_args_list[0].kwargs == {'creationflags': 1}


@pytest.mark.parametrize('job, assigned', [(None, False), (7, False)])
def test_windows_refused_job_still_starts_blender_and_says_so(win_job, popen, caplog, job, assigned):
    """#610: no job, or a refused assignment (a restrictive outer job), is logged, not fatal."""
    win_job.create_job.return_value = job
    win_job.assign_process.return_value = assigned

    assert blender_process.popen(['blender']) is popen.return_value
    assert "will not be ended automatically" in caplog.text


@pytest.mark.parametrize('parent_now, killed', [(100, []), (1, [(555, signal.SIGTERM)])])
def test_linux_child_asks_for_sigkill_on_parent_death(mocker, popen, parent_now, killed):
    """#610: PR_SET_PDEATHSIG(SIGKILL); a worker already gone at prctl time ends the child too."""
    mocker.patch.object(blender_process, 'PLATFORM', 'linux')
    prctl = mocker.patch.object(blender_process, '_prctl')
    mocker.patch.object(parent_death.signal, 'SIGKILL', signal.SIGTERM, create=True)  # absent on Windows
    mocker.patch.object(blender_process.os, 'getpid', return_value=100)

    blender_process.popen(['blender'], start_new_session=True)
    preexec = popen.call_args.kwargs['preexec_fn']
    mocker.patch.object(blender_process.os, 'getpid', return_value=555)
    mocker.patch.object(blender_process.os, 'getppid', return_value=parent_now, create=True)
    kill = mocker.patch.object(blender_process.os, 'kill')
    preexec()

    prctl.assert_called_once_with(1, signal.SIGTERM, 0, 0, 0)
    assert [c.args for c in kill.call_args_list] == killed
    assert popen.call_args.kwargs['start_new_session'] is True


def test_macos_launch_is_unchanged(mocker, popen):
    """#610: macOS has neither mechanism; nothing is added to the launch."""
    mocker.patch.object(blender_process, 'PLATFORM', 'darwin')
    blender_process.popen(['blender'], cwd='x')
    popen.assert_called_once_with(['blender'], cwd='x')


def test_run_returns_output_and_checks_the_exit_code(mocker, popen):
    """#610: ``run`` keeps ``subprocess.run``'s contract for the detection calls."""
    mocker.patch.object(blender_process, 'PLATFORM', 'darwin')
    result = blender_process.run(['blender'], capture_output=True, timeout=5)

    assert (result.returncode, result.stdout, result.stderr) == (0, 'out', 'err')
    assert popen.call_args.kwargs == {'stdout': subprocess.PIPE, 'stderr': subprocess.PIPE}
    popen.return_value.communicate.assert_called_once_with(timeout=5)

    popen.return_value.poll.return_value = 3
    with pytest.raises(subprocess.CalledProcessError):
        blender_process.run(['blender'], check=True)


@pytest.mark.parametrize('error', [subprocess.TimeoutExpired('blender', 5), KeyboardInterrupt()])
def test_run_kills_blender_when_waiting_fails(mocker, popen, error):
    """#610: a timeout or an interrupt never leaves Blender running."""
    mocker.patch.object(blender_process, 'PLATFORM', 'darwin')
    popen.return_value.communicate.side_effect = error

    with pytest.raises(type(error)):
        blender_process.run(['blender'], timeout=5)
    popen.return_value.kill.assert_called_once_with()


def test_every_blender_launch_goes_through_the_helper():
    """#610: a module that builds Blender's environment must not start it by itself."""
    direct = re.compile(r'subprocess\.(Popen|run|call|check_call|check_output)\(')
    users = {path: path.read_text(encoding='utf-8') for path in PACKAGE.rglob('*.py')
             if 'clean_env_for_blender(' in path.read_text(encoding='utf-8') and path.name != 'env_cleanup.py'}

    assert len(users) >= 4  # render, thumbnail, benchmark, GPU list
    starts_none = {'hip_needs.py'}  # only reads where Blender would look for a library (#827)
    assert [p.name for p, text in users.items() if direct.search(text)
            or ('blender_process.' not in text and p.name not in starts_none)] == []
