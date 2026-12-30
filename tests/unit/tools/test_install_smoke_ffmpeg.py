# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""What ``tools/_install_smoke_ffmpeg.py`` accepts of a running manager (issue #835). The check itself runs in CI."""

import pytest

import _install_smoke_ffmpeg as smoke
from check_bundled_ffmpeg import bundled_program
from check_ffmpeg_encodes import frame_problems


@pytest.mark.parametrize("change, problem", [
    ({}, None),
    ({"source": "system"}, "'system'"),
    ({"status": "failed", "error": "verify_runs_timed_out"}, "verify_runs_timed_out"),
    ({"path": "/usr/bin/ffmpeg"}, "path is"),
], ids=["its own", "found on the computer", "failed", "outside the bundle"])
def test_only_the_program_of_the_bundle_passes(tmp_path, change, problem):
    """#835 A-1: the manager itself says that it runs the FFmpeg that came with it."""
    block = {"status": "ready", "source": "installed", "path": str(bundled_program(tmp_path)), "error": None, **change}
    problems = smoke.status_problems(block, tmp_path)
    assert problems == [] if problem is None else problem in "; ".join(problems)


def test_an_answer_without_the_admin_block_is_a_problem(tmp_path):
    """#835: an answer for a person without rights shows nothing about the program."""
    assert smoke.status_problems(smoke.ffmpeg_block({"video_assembly_ready": True}), tmp_path)


def test_a_download_or_a_wrong_data_folder_is_a_problem(tmp_path):
    """#835 A-1: nothing was downloaded, looked for in a folder that is really the manager's."""
    assert smoke.download_problems(tmp_path) == []
    assert "no manager data folder" in smoke.download_problems(tmp_path / "other")[0]
    (tmp_path / "bin" / "ffmpeg" / "8.1").mkdir(parents=True)
    (tmp_path / "bin" / "ffmpeg" / "8.1" / "ffmpeg").write_bytes(b"x")
    assert "downloaded" in smoke.download_problems(tmp_path)[0]


def test_too_few_frames_are_a_problem():
    """#835: a video that lost a frame does not pass."""
    header, frame = "#tb 0: 1/24\n", "0, 0, 0, 1, 9, 0x1\n"
    assert frame_problems("web_h264", header + frame * 3) == []
    assert "2 frames" in frame_problems("web_h264", header + frame * 2)[0]
