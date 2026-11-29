# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""FR-UA-3 / AC-11: ``shared.answers_trust.read_checked`` on real files.

Real Windows DACLs (set with SDDL through ``shared.owner_only_acl``),
real POSIX modes and real links; the ACE parsing and the descriptor-based
reads run for real. The branch-by-branch cases are the unit tests'
(``tests/unit/shared/test_answers_trust_*.py``).
"""
import os
import sys

import pytest

from shared import answers_trust, owner_only_acl
from shared.answers_trust import reader

WINDOWS = sys.platform == 'win32'
windows_dacls = pytest.mark.skipif(not WINDOWS, reason='Windows DACLs')
posix_modes = pytest.mark.skipif(WINDOWS, reason='POSIX mode bits')
DATA = b'[setup]\nmode = worker\n'


@pytest.fixture
def folder(tmp_path):
    """An owner-only folder (Windows: protected DACL; POSIX: 0700)."""
    path = tmp_path / 'answers'
    assert owner_only_acl.create_owner_only_dir(path) is True
    return path


@pytest.fixture
def answers(folder):
    """An owner-only answers file, owner-only from birth."""
    path = folder / 'answers.ini'
    fd = owner_only_acl.create_owner_only_file(path)
    try:
        os.write(fd, DATA)
    finally:
        os.close(fd)
    return path


@pytest.fixture
def link(folder, answers):
    """A symbolic link to the trusted answers file (skipped without the right to make one)."""
    path = folder / 'link.ini'
    try:
        os.symlink(answers, path)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f'cannot create a symbolic link here: {exc}')
    return path


def test_owner_only_file_in_an_owner_only_folder_is_read(answers):
    """FR-UA-3: the file the installer guide asks for (owner-only, in a folder only you change) is accepted."""
    assert answers_trust.read_checked(answers) == answers_trust.CheckedFile(DATA, ())


def test_link_to_a_trusted_file_is_refused(link):
    """FR-UA-3: a link at the path is never followed, even to a file that would pass."""
    result = answers_trust.read_checked(link)
    assert result.data is None
    assert result.problems == (f'The answers file {link} is a link or junction; give the path of the file itself.',)


def test_link_swapped_in_after_the_path_check_is_refused_by_the_open(link):
    """FR-UA-3: the open itself refuses a link (POSIX O_NOFOLLOW; Windows the opened reparse point)."""
    subject = f'The answers file {link}'
    data, problems = reader._open_and_check(link, subject, reader.trusted_accounts(), reader.DEFAULT_LIMIT)
    assert data is None
    assert problems == [f'{subject} is a link or junction; give the path of the file itself.']


@windows_dacls
@pytest.mark.parametrize('target, ace, problem', [
    ('file', '(A;;FR;;;WD)', 'can be read by Everyone'),
    ('file', '(A;;FW;;;BU)', 'can be changed by Users'),
    ('folder', '(A;;FW;;;BU)', 'can be changed by Users'),
], ids=['everyone-reads-file', 'users-write-file', 'users-write-folder'])
def test_windows_ace_for_another_account_is_refused(folder, answers, target, ace, problem):
    """FR-UA-3 (decision b): a read or write ACE for others on the file, or write on its folder, refuses it."""
    path = answers if target == 'file' else folder
    sddl = owner_only_acl.owner_only_sddl(owner_only_acl.current_user_sid()).replace('OICI', '') + ace
    owner_only_acl._win_set_security(str(path), sddl)
    result = answers_trust.read_checked(answers)
    assert result.data is None
    assert len(result.problems) == 1 and problem in result.problems[0]
    assert str(path) in result.problems[0]


@posix_modes
@pytest.mark.parametrize('file_mode, folder_mode, problem', [
    (0o640, 0o700, 'can be read by other accounts (mode 0640)'),
    (0o620, 0o700, 'can be changed by other accounts (mode 0620)'),
    (0o600, 0o770, 'holding the answers file can be changed by other accounts (mode 0770)'),
], ids=['group-reads-file', 'group-writes-file', 'group-writes-folder'])
def test_posix_group_access_is_refused(folder, answers, file_mode, folder_mode, problem):
    """FR-UA-3 / AC-11: a group-readable or group-writable secret, or a group-writable folder, is refused."""
    os.chmod(answers, file_mode)
    os.chmod(folder, folder_mode)
    result = answers_trust.read_checked(answers)
    assert result.data is None
    assert len(result.problems) == 1 and problem in result.problems[0]
