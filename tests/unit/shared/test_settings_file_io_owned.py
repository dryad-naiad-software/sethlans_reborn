# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""``shared.settings_file_io.read_owned_file``: the tray reads its state and the setup
token only from a regular file this user owns (6c security review L1, FR-SEC-1)."""

from __future__ import annotations

import os

import pytest

from shared import settings_file_io


def test_reads_a_regular_owned_file_capped(tmp_path):
    """The happy path: at most ``limit + 1`` bytes, so the caller sees an oversize."""
    path = tmp_path / "state.json"
    path.write_bytes(b"x" * 100)
    assert settings_file_io.read_owned_file(path, 10) == b"x" * 11


def test_symlink_is_refused_not_followed(tmp_path):
    """L1: a link planted in the setup folder is never followed."""
    target = tmp_path / "elsewhere"
    target.write_bytes(b"{}")
    link = tmp_path / "launcher_state.json"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot create a symlink here: {exc}")
    with pytest.raises(OSError):
        settings_file_io.read_owned_file(link, 4096)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFOs on this OS")
def test_fifo_is_refused_without_blocking(tmp_path):
    """L1: a FIFO in place of the file neither blocks the tray's GUI thread nor is read."""
    fifo = tmp_path / "setup_token"
    os.mkfifo(fifo)
    with pytest.raises(OSError):
        settings_file_io.read_owned_file(fifo, 1024)


def test_file_of_another_user_is_refused_windows(tmp_path, mocker):
    """L1 (Windows branch): a file whose owner SID is not this user's is not trusted."""
    path = tmp_path / "setup_token"
    path.write_bytes(b"token")
    mocker.patch.object(settings_file_io, "_IS_WINDOWS", True)
    owned = mocker.patch.object(settings_file_io.owner_only_acl, "is_owned_by_current_user", return_value=False)
    with pytest.raises(OSError, match="not owned"):
        settings_file_io.read_owned_file(path, 1024)
    owned.assert_called_once_with(path)


def test_posix_owner_is_checked_on_the_opened_file_not_the_path(tmp_path, mocker):
    """6c security re-review low (POSIX branch): the owner is the opened file's own uid
    (``fstat``), not a second look-up by path, so a path that looks owned (another file
    swapped in after the open) does not make the opened file trusted."""
    path = tmp_path / "setup_token"
    path.write_bytes(b"token")
    mocker.patch.object(settings_file_io, "_IS_WINDOWS", False)
    mocker.patch.object(settings_file_io.owner_only_acl, "is_owned_by_current_user", return_value=True)
    mocker.patch.object(settings_file_io.os, "geteuid", create=True, return_value=os.stat(path).st_uid + 1)
    with pytest.raises(OSError, match="not owned"):
        settings_file_io.read_owned_file(path, 1024)


def test_owner_only_refuses_a_file_others_may_read(tmp_path):
    """#610: the launcher's record counts only as ``atomic_replace`` leaves it, owner-only."""
    path = tmp_path / "record.json"
    path.write_bytes(b"x")
    path.chmod(0o644)  # on Windows the inherited access list is what is refused
    with pytest.raises(OSError, match="not owner-only"):
        settings_file_io.read_owned_file(path, 10, owner_only=True)

    settings_file_io.atomic_replace(path, b"y")

    assert settings_file_io.read_owned_file(path, 10, owner_only=True) == b"y"


@pytest.mark.skipif(os.name != "nt", reason="POSIX checks the opened file itself, not the path")
def test_a_file_swapped_after_the_open_is_refused(tmp_path, mocker):
    """#610: on Windows the owner is read by path, so the path must still name the opened file."""
    path, other = tmp_path / "record.json", tmp_path / "other.json"
    path.write_bytes(b"x")
    other.write_bytes(b"y")
    mocker.patch.object(settings_file_io.os, "lstat", side_effect=[os.lstat(path), os.lstat(other)])

    with pytest.raises(OSError, match="was replaced"):
        settings_file_io.read_owned_file(path, 10)
