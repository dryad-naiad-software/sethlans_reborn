# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``shared.win_job_check`` with its Win32 calls replaced (Blender scenes
SC-RD-2, security review M1): is a Job's memory limit in force on this
process? Runs on every system: ``sys.platform`` is faked for the module
under test only. The real calls run in
``tests/integration/shared/test_scene_reader_child_process.py``.
"""
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from shared import win_job_check as check

GIB = 1024 ** 3
MEMORY = check.JOB_OBJECT_LIMIT_PROCESS_MEMORY
LAUNCHER_JOB = (0x3000, 0)  # what a venv launcher's own Job showed: kill on close, silent breakaway, no limit


@pytest.fixture
def win32(monkeypatch):
    """Windows, in a Job with no limit of its own, plenty of system commit, and a commit the Job refuses."""
    monkeypatch.setattr(check, 'sys', SimpleNamespace(platform='win32'))
    calls = {
        '_IsProcessInJob': MagicMock(return_value=True),
        '_QueryInformationJobObject': MagicMock(return_value=LAUNCHER_JOB),
        '_GlobalMemoryStatusEx': MagicMock(return_value=100 * GIB),
        '_VirtualAlloc': MagicMock(return_value=(None, check.ERROR_COMMITMENT_LIMIT)),
        '_VirtualFree': MagicMock(return_value=1),
    }
    for name, mock in calls.items():
        monkeypatch.setattr(check, name, mock)
    return calls


def test_own_job_limit_holds_without_a_commit(win32):
    """M1: the reader's own Job with PROCESS_MEMORY at the limit: in force, nothing committed."""
    win32['_QueryInformationJobObject'].return_value = (0x2000 | MEMORY, GIB)
    assert check.memory_limit_in_force(GIB) is True
    win32['_VirtualAlloc'].assert_not_called()


def test_a_nested_job_holds_when_the_commit_is_refused(win32):
    """M1: a venv launcher's nested Job hides the outer limit; a refused 1 GiB commit shows it is in force."""
    assert check.memory_limit_in_force(GIB) is True
    win32['_VirtualAlloc'].assert_called_once_with(GIB)


def test_a_commit_that_succeeds_is_released_and_not_in_force(win32):
    """M1: the read would escape the limit (a Job over the limit, or the launcher raced it): released, False."""
    win32['_QueryInformationJobObject'].return_value = (MEMORY, 4 * GIB)
    win32['_VirtualAlloc'].return_value = (0x1000, 0)
    assert check.memory_limit_in_force(GIB) is False
    win32['_VirtualFree'].assert_called_once_with(0x1000)


@pytest.mark.parametrize('seam, value', [
    ('_IsProcessInJob', False),
    ('_GlobalMemoryStatusEx', 2 * GIB),
    ('_VirtualAlloc', (None, 8)),
], ids=['in no Job', 'system low on commit', 'other commit error'])
def test_no_proof_of_the_limit_is_not_in_force(win32, seam, value):
    """M1: no Job, or a refusal the system itself could have caused, never counts as the limit."""
    getattr(check, seam).return_value = value
    assert check.memory_limit_in_force(GIB) is False


def test_a_failed_query_is_not_in_force_and_logged(win32, caplog):
    """M1: fail closed when Windows refuses the query."""
    win32['_QueryInformationJobObject'].side_effect = OSError('refused')
    with caplog.at_level(logging.WARNING, logger=check.__name__):
        assert check.memory_limit_in_force(GIB) is False
    assert 'OSError' in caplog.text


def test_other_systems_are_never_in_force(monkeypatch):
    """M1: Job Objects exist only on Windows."""
    monkeypatch.setattr(check, 'sys', SimpleNamespace(platform='linux'))
    monkeypatch.setattr(check, '_IsProcessInJob', lambda: pytest.fail('asked Windows'))
    assert check.memory_limit_in_force(GIB) is False
