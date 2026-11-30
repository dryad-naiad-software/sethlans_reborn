# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A fresh set of running ffmpeg processes per manager test (video-output
VO-ENC-9).  Not a test module; the manager conftests import the fixture.

``video_ffmpeg.stop_all()`` is sticky: after it, every new ffmpeg run of
the process is killed and raises ``FFmpegStopped``.  A test that reaches
the real ``stop_all`` (for example through ``waitress_launcher.launch()``)
would otherwise break every later ffmpeg test of the same run.
"""

import pytest


@pytest.fixture(autouse=True)
def fresh_ffmpeg_processes(monkeypatch):
    from workers import video_ffmpeg_run
    monkeypatch.setattr(video_ffmpeg_run, '_PROCESSES', video_ffmpeg_run._Processes())
