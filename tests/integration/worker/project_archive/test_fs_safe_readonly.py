# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``remove_tree`` and folders with the Windows read-only attribute (#772)."""
import os
import stat
import sys

import pytest

from sethlans_worker_agent.project_archive import fs_safe, fs_unlink

pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='Windows read-only folder attribute (#772)')


def _attrs(path):
    return os.lstat(path).st_file_attributes


def _read_only(path):
    return bool(_attrs(path) & stat.FILE_ATTRIBUTE_READONLY)


@pytest.fixture()
def lock():
    """Set the read-only attribute on the path itself; cleared again after the test."""
    locked = []

    def _lock(path):
        os.chmod(path, stat.S_IREAD, follow_symlinks=False)
        locked.append(path)

    yield _lock
    for path in locked:
        if os.path.lexists(path):
            os.chmod(path, stat.S_IREAD | stat.S_IWRITE, follow_symlinks=False)


def _no_handle_delete(monkeypatch):
    """A volume without the delete-ignoring-read-only call: the attribute has to be cleared."""
    def refuse(path):
        raise OSError(22, 'not supported')

    monkeypatch.setattr(fs_unlink, 'unlink_ignore_readonly', refuse)


@pytest.mark.parametrize('handle_delete', [True, False])
def test_nested_read_only_folder_is_removed(tmp_path, lock, monkeypatch, handle_delete):
    """#772: the folder and every folder above it go."""
    if not handle_delete:
        _no_handle_delete(monkeypatch)
    closed = tmp_path / 'a' / 'b' / 'closed'
    closed.mkdir(parents=True)
    (closed / 'file.txt').write_bytes(b'x')
    lock(closed)
    assert fs_safe.remove_tree(tmp_path / 'a') is True
    assert not os.path.lexists(tmp_path / 'a')


def test_read_only_junction_goes_as_a_link_and_the_target_is_untouched(tmp_path, lock):
    """#772: neither the link's removal nor the folder's reaches the target's content or attributes."""
    import _winapi
    target = tmp_path / 'target'
    target.mkdir()
    (target / 'keep.txt').write_bytes(b'precious')
    lock(target / 'keep.txt')
    lock(target)
    before = _attrs(target), _attrs(target / 'keep.txt')
    closed = tmp_path / 'tree' / 'closed'
    closed.mkdir(parents=True)
    _winapi.CreateJunction(str(target), str(closed / 'link'))
    lock(closed / 'link')
    lock(closed)
    assert fs_safe.remove_tree(tmp_path / 'tree') is True
    assert not os.path.lexists(tmp_path / 'tree')
    assert (target / 'keep.txt').read_bytes() == b'precious'
    assert (_attrs(target), _attrs(target / 'keep.txt')) == before


def test_junction_swapped_in_for_a_read_only_folder_is_not_followed(tmp_path, lock, monkeypatch):
    """#772: the entry is looked at again before its attribute changes; a link is left alone."""
    import _winapi
    _no_handle_delete(monkeypatch)
    target = tmp_path / 'target'
    target.mkdir()
    lock(target)
    _winapi.CreateJunction(str(target), str(tmp_path / 'link'))
    lock(tmp_path / 'link')
    before = _attrs(target), _attrs(tmp_path / 'link')
    assert fs_unlink.delete_read_only_dir(str(tmp_path / 'link')) is False
    assert (_attrs(target), _attrs(tmp_path / 'link')) == before


def test_junction_swapped_in_after_the_check_leaves_its_target_alone(tmp_path, lock, monkeypatch):
    """#772: a link that takes the folder's place after the check goes as a link; the target keeps its attribute."""
    import _winapi
    _no_handle_delete(monkeypatch)
    target, link = tmp_path / 'target', tmp_path / 'link'
    target.mkdir()
    lock(target)
    checked = os.lstat(target)
    _winapi.CreateJunction(str(target), str(link))
    lock(link)
    with monkeypatch.context() as patch:
        patch.setattr(fs_unlink.os, 'lstat', lambda path: checked)
        assert fs_unlink.delete_read_only_dir(str(link)) is True
    assert not os.path.lexists(link)
    assert _read_only(target)


def test_read_only_folder_that_stays_keeps_its_attribute(tmp_path, lock, caplog):
    """#772: a file in use keeps the folder; it fails with the first error and stays read-only."""
    closed = tmp_path / 'tree' / 'closed'
    closed.mkdir(parents=True)
    (closed / 'busy.txt').write_bytes(b'x')
    lock(closed)
    with open(closed / 'busy.txt', 'rb'):
        assert fs_safe.remove_tree(tmp_path / 'tree') is False
    assert _read_only(closed)
    warned = [r.getMessage() for r in caplog.records if r.getMessage().startswith('Could not delete directory')]
    assert any('closed' in message and 'WinError 5' in message for message in warned)
