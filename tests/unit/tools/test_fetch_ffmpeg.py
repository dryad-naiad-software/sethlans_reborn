# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``tools/fetch_ffmpeg.py`` and its notice: what the installers may take along (issue #835)."""

import re
import subprocess
from types import SimpleNamespace

import pytest

from tests.unit._fetched_ffmpeg import VERSION_OUTPUT, pin, put_fetched_ffmpeg
from tools import fetch_ffmpeg
from tools.ffmpeg_notice import NoticeError, notice_text, source_of
from workers.services.parts_check.ffmpeg_download_pkg.constants import FFMPEG_SHA256, FFMPEG_URLS


@pytest.fixture
def target(tmp_path, mocker):
    """A folder with a fetched program and an old notice; no download and no program start is real."""
    folder = tmp_path / "ffmpeg"
    put_fetched_ffmpeg(folder)
    (folder / "NOTICE.txt").write_text("old")
    mocker.patch.object(fetch_ffmpeg, "download_and_install_bundled",
                        return_value=SimpleNamespace(status="failed", error="checksum_mismatch"))
    mocker.patch.object(fetch_ffmpeg.subprocess, "run",
                        return_value=subprocess.CompletedProcess([], 0, stdout=VERSION_OUTPUT))
    return folder


def test_a_copy_of_another_pin_is_fetched_again_and_a_failure_stops(target):
    """#835 A-7: the kept program is not the pinned one, and the new download fails."""
    assert fetch_ffmpeg.main(["--target-dir", str(target)]) == 1
    fetch_ffmpeg.download_and_install_bundled.assert_called_once_with(target.resolve())


def test_the_pinned_copy_is_kept_and_gets_a_new_notice(target, monkeypatch):
    """#835: no second download of a copy that still matches its pin."""
    pin(monkeypatch, target)
    assert fetch_ffmpeg.main(["--target-dir", str(target)]) == 0
    fetch_ffmpeg.download_and_install_bundled.assert_not_called()
    assert "Version: n8.1.3-test\n" in (target / "NOTICE.txt").read_text(encoding="utf-8")


@pytest.mark.parametrize("configuration", ["--enable-gpl", "--enable-gpl --enable-version3 --enable-nonfree"])
def test_a_program_under_another_licence_stops_and_leaves_no_notice(target, monkeypatch, configuration):
    """#835 A-6: the notice states GPL 3 or later, so it is not written for a program that is not."""
    pin(monkeypatch, target)
    fetch_ffmpeg.subprocess.run.return_value.stdout = re.sub(
        "configuration: .*", f"configuration: {configuration}", VERSION_OUTPUT)
    assert fetch_ffmpeg.main(["--target-dir", str(target)]) == 1
    assert not (target / "NOTICE.txt").exists()


def test_the_notice_says_the_linux_program_is_unchanged():
    """#852: nothing signs or changes it, neither in the installer nor in the Docker image."""
    assert "is passed on here unchanged.\n" in notice_text("linux-arm64", VERSION_OUTPUT)


@pytest.mark.parametrize("platform_id", sorted(FFMPEG_URLS))
def test_the_notice_names_the_pin_and_its_source(platform_id):
    """#835 A-6: every pin has a source reference, and it is of the version in the pinned address."""
    url = FFMPEG_URLS[platform_id]
    source = source_of(url)
    text = notice_text(platform_id, VERSION_OUTPUT)
    for part in (url, FFMPEG_SHA256[platform_id], source.ffmpeg, source.build_scripts, "n8.1.3-test",
                 "configuration: --enable-gpl", "Copyright (c) 2000-2026 the FFmpeg developers"):
        assert part in text
    commit = re.search(r"-g([0-9a-f]+)-", url)
    assert (f"commit {commit.group(1)}" if commit else "ffmpeg-" + url.split("_")[-1].split("/")[0]) in source.ffmpeg


def test_a_new_pin_without_a_source_reference_stops():
    """#835: raising a pin means giving its source too."""
    with pytest.raises(NoticeError, match="FFMPEG_SOURCES"):
        source_of("https://example.invalid/autobuild-2027-01-31-12-00/ffmpeg.zip")
