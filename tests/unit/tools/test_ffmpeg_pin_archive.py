# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The pin check looks inside each archive (issue #611): the FFmpeg binary
must be a regular file, or the manager's start check would refuse the
install and download again on every start. Small archives, no network.
"""

from __future__ import annotations

import hashlib
import io
import stat
import tarfile
import zipfile

import pytest

from tools import ffmpeg_pin_archive as pa

from ._ffmpeg_pins_helpers import FakeResponse, load_tool

MEMBER = "build/bin/ffmpeg"


def _zip(kind):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as zf:
        zf.writestr("build/ffmpeg/readme.txt", "a folder of that name is not the binary")
        if kind != "missing":
            info = zipfile.ZipInfo(MEMBER)
            info.external_attr = ({"regular": stat.S_IFREG, "symlink": stat.S_IFLNK}[kind] | 0o755) << 16
            zf.writestr(info, "payload")
    return data


def _tar(kind):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:xz", preset=0) as tar:
        other = tarfile.TarInfo("build/bin/other")
        other.size = 3
        tar.addfile(other, io.BytesIO(b"abc"))
        if kind != "missing":
            info = tarfile.TarInfo(MEMBER)
            info.type = {"regular": tarfile.REGTYPE, "symlink": tarfile.SYMTYPE, "hardlink": tarfile.LNKTYPE}[kind]
            info.linkname = "" if kind == "regular" else "build/bin/other"
            tar.addfile(info, io.BytesIO(b""))
    return data


@pytest.mark.parametrize("make, url", [(_zip, "u.zip"), (_tar, "u.tar.xz")], ids=["zip", "tar_xz"])
def test_regular_binary_is_found(make, url):
    """Issue #611: the path reported is the one the manager looks up."""
    assert pa.regular_binary_member(make("regular"), url, "linux-x64") == MEMBER


@pytest.mark.parametrize(
    "make, url, kind, reason",
    [(_zip, "u.zip", "symlink", "is a symbolic link"),
     (_zip, "u.zip", "missing", "no file named ffmpeg"),
     (_tar, "u.tar.xz", "symlink", "is a symbolic link"),
     (_tar, "u.tar.xz", "hardlink", "is a hard link"),
     (_tar, "u.tar.xz", "missing", "no file named ffmpeg")],
    ids=["zip_symlink", "zip_missing", "tar_symlink", "tar_hardlink", "tar_missing"],
)
def test_binary_that_cannot_be_compared_is_refused(make, url, kind, reason):
    """Issue #611: a link or a missing binary fails the pin check."""
    with pytest.raises(pa.ArchiveError, match=reason):
        pa.regular_binary_member(make(kind), url, "linux-x64")


def test_binary_path_stored_twice_is_refused():
    """Issue #611: two copies under one path would leave it open which one counts."""
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:xz", preset=0) as tar:
        for _ in range(2):
            tar.addfile(tarfile.TarInfo(MEMBER), io.BytesIO(b""))
    with pytest.raises(pa.ArchiveError, match="is in the archive twice"):
        pa.regular_binary_member(data, "u.tar.xz", "linux-x64")


def test_windows_needs_the_exe_name():
    """Issue #611: the installer looks for ffmpeg.exe on Windows."""
    with pytest.raises(pa.ArchiveError, match="no file named ffmpeg.exe"):
        pa.regular_binary_member(_zip("regular"), "u.zip", "windows-x64")


@pytest.mark.parametrize("url", ["u.zip", "u.tar.xz"])
def test_unreadable_archive_is_refused(url):
    """Issue #611: a broken archive is a clear failure, not a traceback."""
    with pytest.raises(pa.ArchiveError, match="cannot read the archive"):
        pa.regular_binary_member(io.BytesIO(b"not an archive"), url, "linux-x64")


def test_member_limit(mocker):
    """Issue #611: the inspection is bounded."""
    mocker.patch.object(pa, "MAX_MEMBERS", 1)
    with pytest.raises(pa.ArchiveError, match="inspection limits"):
        pa.regular_binary_member(_tar("regular"), "u.tar.xz", "linux-x64")


@pytest.mark.parametrize("kind, ok", [("regular", True), ("symlink", False)])
def test_pin_check_inspects_the_downloaded_bytes(mocker, capsys, kind, ok):
    """Issue #611: the tool looks inside what it downloaded, per platform."""
    tool = load_tool()
    body = _zip(kind).getvalue()
    url = "https://example.invalid/f.zip"
    mocker.patch.object(tool, "_open", return_value=FakeResponse([body]))
    pins = dict.fromkeys(["macos-arm64", "macos-x64"], hashlib.sha256(body).hexdigest())

    assert tool.check_url(url, list(pins), pins) is ok

    out = capsys.readouterr().out
    for pid in pins:
        assert (f"OK       [{pid}] regular file {MEMBER}" if ok else f"BADFILE  [{pid}]") in out
