# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The bundled FFmpeg is checked against the pinned archive at each start
(issue #611): the data folder is writable, so a binary found there is run
only when it matches. No downloads: the "upstream" archive is built here.
"""

from __future__ import annotations

import hashlib
import io
import os
import platform
import shutil
import tarfile
import zipfile

import pytest

from workers.services.parts_check import ffmpeg as ffmpeg_part
from workers.services.parts_check.ffmpeg_download_pkg import install, pinned_archive

BINARY = "ffmpeg.exe" if platform.system() == "Windows" else "ffmpeg"
MEMBER = f"build/bin/{BINARY}"
GOOD = b"\x7fELF genuine build"


def _build(path, content):
    if path.name.endswith(".zip"):
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr(MEMBER, content)
        return
    with tarfile.open(path, "w:xz", preset=0) as tar:
        info = tarfile.TarInfo(MEMBER)
        info.size = len(content)
        tar.addfile(info, io.BytesIO(content))


@pytest.fixture(params=[".zip", ".tar.xz"], ids=["zip", "tar_xz"])
def farm(request, tmp_path, mocker):
    """A pinned fake upstream archive, a fake download, and no PATH ffmpeg."""
    suffix = request.param
    upstream = tmp_path / ("upstream" + suffix)
    _build(upstream, GOOD)
    pins = {"test-os": hashlib.sha256(upstream.read_bytes()).hexdigest()}
    urls = {"test-os": "https://example.invalid/ffmpeg" + suffix}
    for module in (install, pinned_archive):
        mocker.patch.object(module, "FFMPEG_SHA256", pins)
        mocker.patch.object(module, "FFMPEG_URLS", urls)
        mocker.patch.object(module, "get_platform_id", return_value="test-os")
    download = mocker.patch.object(
        install, "stream_download", side_effect=lambda url, dest: shutil.copy(upstream, dest),
    )
    verify = mocker.patch.object(install, "verify_runs", return_value=True)
    mocker.patch.object(ffmpeg_part, "verify_runs", verify)
    mocker.patch.object(ffmpeg_part, "get_data_dir", return_value=tmp_path)
    mocker.patch.object(ffmpeg_part, "_read_manager_ini_override", return_value=None)
    mocker.patch.object(ffmpeg_part.shutil, "which", return_value=None)
    assert ffmpeg_part.check_ffmpeg().status == "ready"  # first start installs
    download.reset_mock()
    verify.reset_mock()
    install_dir = tmp_path / "bin" / "ffmpeg" / "8.1"
    return {
        "download": download,
        "verify": verify,
        "install_dir": install_dir,
        "binary": install_dir / MEMBER,
        "archive": install_dir / ("source-archive" + suffix),
    }


def test_matching_binary_is_used_without_a_download(farm):
    """Issue #611: an untouched install passes the check at the next start."""
    status = ffmpeg_part.check_ffmpeg()

    assert (status.status, status.source, status.path) == ("ready", "bundled", str(farm["binary"]))
    farm["download"].assert_not_called()


def _replace_binary(farm):
    farm["binary"].write_bytes(b"\x7fELF planted build")


def _replace_binary_and_archive(farm):
    """A writer who forges both still cannot forge the pinned digest."""
    _replace_binary(farm)
    _build(farm["archive"], b"\x7fELF planted build")


def _remove_archive(farm):
    farm["archive"].unlink()


def _plant_extra_binary(farm):
    shutil.rmtree(farm["install_dir"] / "build")
    (farm["install_dir"] / BINARY).write_bytes(GOOD)


def _link_binary(farm):
    """A link is refused even while its target still has the right bytes."""
    target = farm["install_dir"] / "elsewhere"
    farm["binary"].rename(target)
    try:
        os.symlink(target, farm["binary"])
    except OSError:
        pytest.skip("this account may not create symbolic links")


@pytest.mark.parametrize(
    "tamper", [_replace_binary, _replace_binary_and_archive, _remove_archive, _plant_extra_binary, _link_binary],
    ids=["binary", "binary_and_archive", "archive_missing", "moved_binary", "symlinked_binary"],
)
def test_tampering_downloads_again_before_anything_runs(farm, tamper):
    """Issue #611: a changed install is fetched again and never executed."""
    tamper(farm)
    ran = []
    farm["verify"].side_effect = lambda binary: ran.append(binary.read_bytes()) or True

    status = ffmpeg_part.check_ffmpeg()

    assert status.status == "ready"
    farm["download"].assert_called_once()
    assert ran == [GOOD]  # only the freshly extracted binary ran
    assert farm["binary"].read_bytes() == GOOD


def test_last_of_two_tar_entries_is_the_one_compared(tmp_path, mocker):
    """Issue #611: extraction keeps the last copy of a path, so that one must match."""
    archive = tmp_path / "source-archive.tar.xz"
    with tarfile.open(archive, "w:xz", preset=0) as tar:
        for content in (b"first copy", GOOD):
            info = tarfile.TarInfo(MEMBER)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    mocker.patch.object(pinned_archive, "get_platform_id", return_value="test-os")
    mocker.patch.object(pinned_archive, "FFMPEG_URLS", {"test-os": "u.tar.xz"})
    mocker.patch.object(
        pinned_archive, "FFMPEG_SHA256", {"test-os": hashlib.sha256(archive.read_bytes()).hexdigest()})
    binary = tmp_path / MEMBER
    binary.parent.mkdir(parents=True)
    binary.write_bytes(GOOD)

    assert pinned_archive.matches_pinned_archive(tmp_path, binary)


def test_path_ffmpeg_is_not_checked_against_the_pin(mocker):
    """Issue #611: a PATH binary is the admin's own and is used as it is."""
    mocker.patch.object(ffmpeg_part, "cleanup_stale_partials")
    mocker.patch.object(ffmpeg_part, "_read_manager_ini_override", return_value=None)
    mocker.patch.object(ffmpeg_part.shutil, "which", return_value="/usr/bin/ffmpeg")
    mocker.patch.object(ffmpeg_part, "verify_runs", return_value=True)
    mocker.patch.object(ffmpeg_part, "parse_major_version", return_value=8)
    check = mocker.patch.object(ffmpeg_part, "matches_pinned_archive")

    assert ffmpeg_part.check_ffmpeg().source == "system"
    check.assert_not_called()
