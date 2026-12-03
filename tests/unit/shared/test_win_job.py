# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``shared.win_job`` with its Win32 calls replaced (Blender scenes SC-RD-2;
the Caddy Job, issue #108). Runs on every system: ``sys.platform`` is
faked for the module under test only.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from shared import win_job

KILL = win_job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
MEMORY = win_job.JOB_OBJECT_LIMIT_PROCESS_MEMORY
GIB = 1024 ** 3


@pytest.fixture
def win32(monkeypatch):
    """The Win32 seams as mocks, ``sys.platform`` as Windows: the mocks by seam name."""
    monkeypatch.setattr(win_job, 'sys', SimpleNamespace(platform='win32'))
    calls = {
        '_CreateJobObjectW': MagicMock(return_value=0xBEEF),
        '_SetInformationJobObject': MagicMock(return_value=1),
        '_AssignProcessToJobObject': MagicMock(return_value=1),
        '_OpenProcess': MagicMock(return_value=0x77),
        '_CloseHandle': MagicMock(return_value=1),
    }
    for name, mock in calls.items():
        monkeypatch.setattr(win_job, name, mock)
    return calls


@pytest.mark.parametrize('limit, flags, value', [(None, KILL, 0), (GIB, KILL | MEMORY, GIB)],
                         ids=['kill on close only', 'with the process memory limit'])
def test_create_job_sets_kill_on_close_and_the_memory_limit(win32, limit, flags, value):
    """SC-RD-2: every Job kills its members on close; the memory limit adds PROCESS_MEMORY and its bytes."""
    assert win_job.create_job(process_memory_limit=limit) == 0xBEEF
    win32['_SetInformationJobObject'].assert_called_once_with(0xBEEF, flags, value)


@pytest.mark.parametrize('seam, outcome', [
    ('_CreateJobObjectW', {'return_value': None}),
    ('_CreateJobObjectW', {'side_effect': OSError('x')}),
    ('_SetInformationJobObject', {'return_value': 0}),
    ('_SetInformationJobObject', {'side_effect': OSError('x')}),
], ids=['create null', 'create raises', 'set info refused', 'set info raises'])
def test_create_job_failure_is_none_and_logged(win32, caplog, seam, outcome):
    """SC-RD-2, #108: a refused Job is None with a warning, never raised; a made handle is closed."""
    win32[seam].configure_mock(**outcome)
    assert win_job.create_job(process_memory_limit=GIB) is None
    assert seam.lstrip('_') in caplog.text
    if seam == '_SetInformationJobObject':
        win32['_CloseHandle'].assert_called_once_with(0xBEEF)


def test_other_systems_get_no_job(monkeypatch):
    """SC-RD-2: off Windows there is no Job and no Win32 call; assign and close do nothing."""
    monkeypatch.setattr(win_job, 'sys', SimpleNamespace(platform='linux'))
    monkeypatch.setattr(win_job, '_CreateJobObjectW', MagicMock(side_effect=AssertionError))
    assert win_job.create_job(process_memory_limit=GIB) is None
    assert win_job.assign_process(0xBEEF, 123) is False
    win_job.close_job(0xBEEF)


def test_assign_a_popen_uses_its_own_handle(win32):
    """#108, SC-RD-2: a Popen is assigned through its handle; nothing is opened or closed."""
    assert win_job.assign_process(0xBEEF, SimpleNamespace(_handle=0xABCD)) is True
    win32['_AssignProcessToJobObject'].assert_called_once_with(0xBEEF, 0xABCD)
    win32['_OpenProcess'].assert_not_called()
    win32['_CloseHandle'].assert_not_called()


@pytest.mark.parametrize('assigned', [1, 0], ids=['accepted', 'refused'])
def test_assign_a_pid_opens_and_closes_a_handle(win32, assigned):
    """SC-RD-2: an int pid is opened for the assignment and its handle closed either way."""
    win32['_AssignProcessToJobObject'].return_value = assigned
    assert win_job.assign_process(0xBEEF, 4242) is bool(assigned)
    win32['_OpenProcess'].assert_called_once_with(4242)
    win32['_AssignProcessToJobObject'].assert_called_once_with(0xBEEF, 0x77)
    win32['_CloseHandle'].assert_called_once_with(0x77)


def test_assign_a_pid_that_cannot_be_opened_is_false(win32):
    """SC-RD-2: a pid Windows will not open is not assigned (False), never raised."""
    win32['_OpenProcess'].return_value = None
    assert win_job.assign_process(0xBEEF, 4242) is False
    win32['_AssignProcessToJobObject'].assert_not_called()


def test_close_job_closes_the_handle(win32):
    """SC-RD-2: close_job closes the Job's handle (KILL_ON_JOB_CLOSE then kills the members); None is a no-op."""
    win_job.close_job(None)
    win_job.close_job(0xBEEF)
    win32['_CloseHandle'].assert_called_once_with(0xBEEF)


def test_a_non_positive_memory_limit_is_refused(win32):
    """SC-RD-2: a zero limit would mean no limit to Windows; it is a caller error."""
    with pytest.raises(ValueError):
        win_job.create_job(process_memory_limit=0)
