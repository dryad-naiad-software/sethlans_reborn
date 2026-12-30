# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``tools/check_bundled_ffmpeg.py``: the build's check of the FFmpeg in the manager bundle (issue #835)."""

import shutil

import pytest

from tests.unit._fetched_ffmpeg import put_fetched_ffmpeg
from tools import check_bundled_ffmpeg


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Run the check on a good bundle after ``spoil(folder)``, on the named system."""
    def _run(system, spoil=lambda folder: None):
        monkeypatch.setattr("platform.system", lambda: system)
        program = put_fetched_ffmpeg(tmp_path / "fetched")
        folder = tmp_path / "manager" / "_internal" / "ffmpeg"
        folder.mkdir(parents=True)
        shutil.copy2(program, folder)
        for name in ("COPYING.GPLv3", "NOTICE.txt"):
            (folder / name).write_text("text")
        spoil(folder)
        return check_bundled_ffmpeg.main([str(tmp_path / "manager"), "--fetched", str(tmp_path / "fetched")])
    return _run


@pytest.mark.parametrize("spoil, code", [
    (lambda folder: None, 0),
    (lambda folder: (folder / "ffmpeg").write_bytes(b"the packed program"), 1),
    (lambda folder: (folder / "NOTICE.txt").unlink(), 1),
], ids=["as fetched", "changed on the way", "no notice"])
def test_the_bundled_program_is_the_fetched_one(run, spoil, code):
    """#835 A-6, A-7: a build that changed the program or lost a licence file stops."""
    assert run("Linux", spoil) == code


@pytest.mark.parametrize("archs, code", [("arm64\n", 0), ("x86_64 arm64\n", 1)])
def test_on_a_mac_the_program_is_for_apple_silicon_only(run, monkeypatch, archs, code):
    """#835 A-4: the app for Apple Silicon holds a native FFmpeg (the Mac's own tools are stubbed)."""
    monkeypatch.setattr(check_bundled_ffmpeg, "_run", lambda cmd: archs if cmd[0] == "lipo" else "")
    assert run("Darwin") == code
