# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tests for :mod:`launcher.single_instance` (FR-14b; security review M1).

They use the real OS lock (``msvcrt.locking`` or ``flock``) on a file in a
temporary folder, held for a moment.
"""

from __future__ import annotations

import os
import subprocess
import sys

import psutil
import pytest

from launcher import single_instance
from shared import owner_only_acl

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


def test_a_second_lock_on_a_folder_fails_and_another_folder_is_free(tmp_path):
    """"Running" is per settings folder; a released lock can be taken again."""
    first = single_instance.acquire_single_instance_lock(tmp_path / "a")
    try:
        assert first is not None
        assert single_instance.acquire_single_instance_lock(tmp_path / "a") is None
        other = single_instance.acquire_single_instance_lock(tmp_path / "b")
        assert other is not None
        single_instance.release_lock(other)
    finally:
        single_instance.release_lock(first)
    again = single_instance.acquire_single_instance_lock(tmp_path / "a")
    assert again is not None
    single_instance.release_lock(again)


def test_a_lock_file_another_account_owns_is_refused(tmp_path, monkeypatch):
    """#360: a lock file planted by another account is refused, not locked or replaced,
    and the refusal leaves no lock behind."""
    path = tmp_path / single_instance.LOCKFILE_NAME
    path.write_bytes(b"planted")
    with monkeypatch.context() as other:
        other.setattr(owner_only_acl, "is_owned_by_current_user", lambda _path: False)
        other.setattr(os, "geteuid", lambda: os.lstat(path).st_uid + 1, raising=False)
        with pytest.raises(single_instance.LockFileError, match="another account"):
            single_instance.acquire_single_instance_lock(tmp_path)
    assert path.read_bytes() == b"planted"
    lock = single_instance.acquire_single_instance_lock(tmp_path)
    assert lock is not None
    single_instance.release_lock(lock)


@pytest.mark.parametrize("seen_by_first_look", [True, False], ids=["standing", "swapped-in"])
@pytest.mark.parametrize("target_exists", [True, False], ids=["target", "dangling"])
def test_a_link_as_the_lock_file_is_refused(tmp_path, monkeypatch, target_exists, seen_by_first_look):
    """#360: a symbolic link at the lock path is refused, also one put there after the
    first look (``swapped-in``); a link's missing target is not created by a standing one."""
    target = tmp_path / "target"
    if target_exists:
        target.write_bytes(b"")
    try:
        os.symlink(target, tmp_path / single_instance.LOCKFILE_NAME)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot make a file link here (needs the privilege): {exc}")
    if not seen_by_first_look:
        monkeypatch.setattr(single_instance, "is_link", lambda _path: False)
    with pytest.raises(single_instance.LockFileError):
        single_instance.acquire_single_instance_lock(tmp_path)
    if seen_by_first_look:
        assert target.exists() is target_exists


@pytest.mark.skipif(os.name != "nt", reason="the look before and after the open is Windows' stand-in for O_NOFOLLOW")
@pytest.mark.parametrize("owner,name,answer", [(single_instance, "is_link", True), (os.path, "samestat", False)],
                         ids=["before-open", "after-open"])
def test_windows_refuses_what_its_link_checks_report(tmp_path, monkeypatch, owner, name, answer):
    """#360: both Windows link checks refuse, without the privilege a real file link needs."""
    with monkeypatch.context() as patched:
        patched.setattr(owner, name, lambda *_args: answer)
        with pytest.raises(single_instance.LockFileError, match="is a link"):
            single_instance.acquire_single_instance_lock(tmp_path)


def test_a_lock_path_that_cannot_be_opened_is_a_lock_file_error(tmp_path):
    """#360: a folder at the lock path fails with the clear message, not a bare OS error."""
    (tmp_path / single_instance.LOCKFILE_NAME).mkdir()
    with pytest.raises(single_instance.LockFileError, match="Delete it"):
        single_instance.acquire_single_instance_lock(tmp_path)


def test_an_own_lock_file_others_can_open_is_made_private(tmp_path):
    """#360: a loose lock file of this account (another could open and hold it) is tightened."""
    path = tmp_path / single_instance.LOCKFILE_NAME
    path.write_bytes(b"")
    os.chmod(path, 0o666)
    assert not owner_only_acl.verify_owner_only(path)
    lock = single_instance.acquire_single_instance_lock(tmp_path)
    try:
        assert lock is not None
        assert owner_only_acl.verify_owner_only(path)
    finally:
        single_instance.release_lock(lock)


def test_a_loose_lock_file_that_cannot_be_made_private_is_refused(tmp_path, monkeypatch):
    """#360: no lock is taken on a file that stays open to others."""
    def denied(*_args):
        raise PermissionError("denied")

    path = tmp_path / single_instance.LOCKFILE_NAME
    path.write_bytes(b"")
    os.chmod(path, 0o666)
    monkeypatch.setattr(single_instance, "make_owner_only", denied)
    monkeypatch.setattr(os, "fchmod", denied, raising=False)
    with pytest.raises(single_instance.LockFileError, match="could not be made private"):
        single_instance.acquire_single_instance_lock(tmp_path)


@pytest.mark.skipif(os.name != "nt", reason="only Windows reports Everyone as the owner on FAT and exFAT")
def test_a_drive_without_file_owners_is_named_in_the_message(tmp_path, monkeypatch):
    """#360: an Everyone owner is a FAT or exFAT drive, not another account's planted file."""
    monkeypatch.setattr(owner_only_acl, "_win_read_security",
                        lambda _path: (False, owner_only_acl.EVERYONE_SID, None))
    with pytest.raises(single_instance.LockFileError, match="must be on an NTFS drive") as raised:
        single_instance.acquire_single_instance_lock(tmp_path)
    assert "Delete it" not in str(raised.value)


def test_a_hard_link_as_the_lock_file_is_refused_and_left_as_it_was(tmp_path):
    """#360: the lock path as another name of this account's file must not tighten that file."""
    other = tmp_path / "other"
    other.write_bytes(b"keep")
    os.chmod(other, 0o666)
    os.link(other, tmp_path / single_instance.LOCKFILE_NAME)
    with pytest.raises(single_instance.LockFileError, match="hard links"):
        single_instance.acquire_single_instance_lock(tmp_path)
    assert not owner_only_acl.verify_owner_only(other)


def _short_name(path) -> str:
    import ctypes
    buffer = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, len(buffer))
    return buffer.value if length else ""


def _link(target, link) -> None:
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


@pytest.mark.parametrize("spelling", ["link", "short-name"])
def test_two_spellings_of_one_folder_share_the_lock(tmp_path, spelling):
    """Security review M1: a junction, symlink or 8.3 short name of the settings folder
    reaches the same lock file, so it cannot start a second launcher there."""
    folder = tmp_path / "a long settings folder name"
    folder.mkdir()
    if spelling == "short-name":
        other = _short_name(folder) if os.name == "nt" else ""
        if not other or os.path.normcase(other) == os.path.normcase(str(folder)):
            pytest.skip("no different 8.3 short name on this file system")
    else:
        other = tmp_path / "link"
        try:
            _link(folder, other)
        except (OSError, NotImplementedError) as exc:
            pytest.skip(f"cannot make a link here: {exc}")
    first = single_instance.acquire_single_instance_lock(folder)
    try:
        assert first is not None
        assert single_instance.acquire_single_instance_lock(other) is None
    finally:
        single_instance.release_lock(first)


@pytest.mark.timeout(60)
def test_the_lock_goes_with_the_process(tmp_path):
    """FR-14b: a launcher that dies (no release) leaves the lock free for the next one."""
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from launcher import single_instance as s; "
            "lock = s.acquire_single_instance_lock(sys.argv[2]); print('locked' if lock else 'busy', flush=True); "
            "sys.stdin.readline()")
    child = subprocess.Popen([sys.executable, "-c", code, PROJECT_ROOT, str(tmp_path)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "locked"
        assert single_instance.acquire_single_instance_lock(tmp_path) is None
    finally:
        # A venv's python.exe on Windows runs the interpreter as its own child.
        for proc in [*psutil.Process(child.pid).children(recursive=True), child]:
            proc.kill()
            proc.wait(timeout=30)
        child.stdin.close()
        child.stdout.close()
    lock = single_instance.acquire_single_instance_lock(tmp_path)
    assert lock is not None
    single_instance.release_lock(lock)
