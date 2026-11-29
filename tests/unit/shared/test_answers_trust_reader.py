# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""FR-UA-3: ``shared.answers_trust.read_checked`` paths, with who-may-use-it mocked.

The access readers (``_access_of_fd``, ``folder_access``) and the
trusted accounts are replaced by made-up POSIX records, so every case runs
the same on every OS; the real ACLs and modes are in
``tests/integration/shared/test_answers_trust_files.py``.
"""
import errno
import os
import stat
import sys
from types import SimpleNamespace

import pytest

from shared.answers_trust import reader
from shared.answers_trust.rules import PosixAccess

TRUSTED = frozenset({0, 1000})
GOOD = PosixAccess(1000, 0o600)
GOOD_FOLDER = PosixAccess(1000, 0o700)


@pytest.fixture
def access(mocker):
    """Every object trusted unless a test says otherwise; records the fd checked."""
    seen = {}

    def of_fd(fd):
        seen['fd'] = fd
        return seen.get('file', GOOD)

    mocker.patch.object(reader, 'trusted_accounts', return_value=TRUSTED)
    mocker.patch.object(reader, '_access_of_fd', side_effect=of_fd)
    mocker.patch.object(reader, 'folder_access', side_effect=lambda folder: seen.get('folder', GOOD_FOLDER))
    return seen


@pytest.fixture
def answers(tmp_path):
    path = tmp_path / 'answers.ini'
    path.write_bytes(b'[setup]\nmode = worker\n')
    return path


def test_trusted_file_is_read(access, answers):
    """FR-UA-3: a file only trusted accounts can use is returned whole, with no problems."""
    result = reader.read_checked(answers)
    assert result.ok and result.data == b'[setup]\nmode = worker\n'


def test_the_open_file_is_the_one_checked_and_read(access, answers, tmp_path, mocker):
    """FR-UA-3: one descriptor is checked and read, so a swap at the path after the open is not read."""
    other = tmp_path / 'other.ini'
    other.write_bytes(b'opened')
    real_open = reader._open
    opened = {}

    def open_other(path):
        opened['fd'] = real_open(other)
        return opened['fd']

    mocker.patch.object(reader, '_open', side_effect=open_other)
    assert reader.read_checked(answers).data == b'opened'
    assert access['fd'] == opened['fd']


@pytest.mark.parametrize('make, problem', [
    (lambda p: None, 'does not exist.'),
    (lambda p: p.mkdir(), 'is a folder, not a file.'),
], ids=['missing', 'folder'])
def test_missing_file_or_folder_is_refused(access, tmp_path, make, problem):
    """FR-UA-3: only a regular file is read."""
    path = tmp_path / 'answers.ini'
    make(path)
    assert reader.read_checked(path).problems == (f'The answers file {path} {problem}',)


def test_link_at_the_path_is_refused_not_opened(access, answers, mocker):
    """FR-UA-3: a symlink or junction at the path is refused before any open."""
    mocker.patch.object(reader, 'is_link', return_value=True)
    opener = mocker.patch.object(reader, '_open')
    result = reader.read_checked(answers, what='password file')
    assert result.problems == (f'The password file {answers} is a link or junction; give the path of the file itself.',)
    opener.assert_not_called()


@pytest.mark.parametrize('code', [errno.ELOOP, errno.EMLINK])
def test_link_swapped_in_before_the_open_is_refused(access, answers, mocker, code):
    """FR-UA-3: O_NOFOLLOW refusing a link swapped in after the lstat reads as a link problem."""
    mocker.patch.object(reader, '_open', side_effect=OSError(code, 'link'))
    assert reader.read_checked(answers).problems == (
        f'The answers file {answers} is a link or junction; give the path of the file itself.',)


def test_reparse_point_opened_is_refused(access, answers, mocker):
    """FR-UA-3: Windows opens a link itself (FILE_FLAG_OPEN_REPARSE_POINT); its attribute refuses it."""
    fake = SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
    mocker.patch.object(reader.os, 'fstat', return_value=fake)
    assert reader.read_checked(answers).problems == (
        f'The answers file {answers} is a link or junction; give the path of the file itself.',)


def test_not_a_regular_file_once_open_is_refused(access, answers, mocker):
    """FR-UA-3: the opened object itself must be a regular file (e.g. a FIFO swapped in)."""
    mocker.patch.object(reader.os, 'fstat', return_value=SimpleNamespace(st_mode=stat.S_IFIFO | 0o600))
    assert reader.read_checked(answers).problems == (f'The answers file {answers} is not a regular file.',)


def test_folder_others_can_change_is_refused_before_the_open(access, answers, mocker):
    """FR-UA-3 (decision b): the folder is checked for change by others; the file is then not even opened."""
    access['folder'] = PosixAccess(1000, 0o777)
    opener = mocker.patch.object(reader, '_open')
    folder = os.path.realpath(answers.parent)
    assert reader.read_checked(answers) == reader.CheckedFile(None, (
        f'The folder {folder} holding the answers file can be changed by other accounts (mode 0777); '
        f'remove the group and other write permission.',))
    opener.assert_not_called()


def test_every_file_problem_is_reported_and_no_bytes(access, answers):
    """FR-UA-3: change and read problems of the open file are both listed; the contents never appear."""
    access['file'] = PosixAccess(1000, 0o666)
    result = reader.read_checked(answers)
    assert result.data is None
    assert [problem.split(' (mode')[0] for problem in result.problems] == [
        f'The answers file {answers} can be changed by other accounts',
        f'The answers file {answers} can be read by other accounts',
    ]
    assert all('mode = worker' not in problem for problem in result.problems)


@pytest.mark.parametrize('where', ['_access_of_fd', 'folder_access'])
def test_access_that_cannot_be_read_fails_closed(access, answers, mocker, where):
    """FR-UA-3: an error reading who may use the file or folder is a problem, not a pass."""
    mocker.patch.object(reader, where, side_effect=PermissionError(13, 'denied'))
    result = reader.read_checked(answers)
    assert result.data is None and len(result.problems) == 1
    assert result.problems[0].endswith('could not be checked (permission denied).')


def test_open_error_is_a_problem(access, answers, mocker):
    """FR-UA-3: a file this account cannot open is reported, not raised."""
    mocker.patch.object(reader, '_open', side_effect=PermissionError(13, 'denied'))
    assert reader.read_checked(answers).problems == (
        f'The answers file {answers} could not be opened (permission denied).',)


def test_file_over_the_limit_is_refused(access, answers):
    """FR-UA-3: the read is capped; a larger file is refused rather than cut."""
    result = reader.read_checked(answers, limit=4)
    assert result.problems == (f'The answers file {answers} is larger than 4 bytes.',)


def test_unknown_identity_fails_closed(answers, mocker):
    """FR-UA-3: without this account's identity nothing can be trusted."""
    mocker.patch.object(reader, 'trusted_accounts', side_effect=OSError(5, 'denied'))
    result = reader.read_checked(answers)
    assert result.data is None and 'identity could not be read' in result.problems[0]


class TestTrustedAccounts:

    def test_windows_user_token_owner_and_system_accounts(self, mocker):
        """FR-UA-3: Windows trusts the user (and token owner), Administrators, SYSTEM, TrustedInstaller."""
        mocker.patch.object(reader, '_is_windows', return_value=True)
        mocker.patch.object(reader.owner_only_acl, 'current_owner_sids', return_value=frozenset({'S-1-5-21-9'}))
        assert reader.trusted_accounts() == frozenset({'S-1-5-21-9'}) | reader.owner_only_acl.SYSTEM_OWNER_SIDS

    def test_posix_root_and_the_euid(self, mocker, monkeypatch):
        """FR-UA-3: POSIX trusts root and the effective uid."""
        mocker.patch.object(reader, '_is_windows', return_value=False)
        monkeypatch.setattr(reader.os, 'geteuid', lambda: 1234, raising=sys.platform != 'win32')
        assert reader.trusted_accounts() == frozenset({0, 1234})
