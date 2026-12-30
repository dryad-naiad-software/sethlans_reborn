# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The FFmpeg that came with Sethlans, and its place in the order (#835, #852).

Only the start of a program is replaced: each path answers as the test
says, and a path the test does not name does not exist.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from workers.services.parts_check import ffmpeg as ffmpeg_part
from workers.services.parts_check import registry
from workers.services.parts_check.ffmpeg_download_pkg import installed, verify
from workers.services.parts_check.ffmpeg_download_pkg.constants import FFMPEG_VERSION, ffmpeg_binary_name

ON_PATH = "/usr/bin/ffmpeg"
DOWNLOADED = registry.Status(status="ready", source="bundled", version=FFMPEG_VERSION, path="/data/ffmpeg")


class Computer:
    """An installed Sethlans: which FFmpeg programs exist and how each one answers."""

    def __init__(self, bundle, override, which, download):
        self.installed = str(bundle / "ffmpeg" / ffmpeg_binary_name())
        self.override, self.which, self.download = override, which, download
        self.programs = {}
        self.started = []

    def run(self, argv, **kwargs):
        self.started.append(argv[0])
        answer = self.programs.get(argv[0])
        if answer is None:
            raise FileNotFoundError(argv[0])
        if answer == "timeout":
            raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
        out = "ffmpeg version 8.1 Copyright\n"
        return subprocess.CompletedProcess(argv, answer, out if kwargs["text"] else out.encode(), "")


@pytest.fixture
def computer(tmp_path, mocker, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "bundle"), raising=False)
    mocker.patch.object(ffmpeg_part, "get_data_dir", return_value=tmp_path / "data")
    made = Computer(
        tmp_path / "bundle",
        mocker.patch.object(ffmpeg_part, "_read_manager_ini_override", return_value=None),
        mocker.patch.object(ffmpeg_part.shutil, "which", return_value=None),
        mocker.patch.object(ffmpeg_part, "download_and_install_bundled", return_value=DOWNLOADED),
    )
    mocker.patch.object(verify.subprocess, "run", side_effect=made.run)
    return made


def test_835_installed_copy_is_used_before_the_path(computer):
    computer.which.return_value = ON_PATH
    computer.programs = {computer.installed: 0, ON_PATH: 0}
    assert ffmpeg_part.check_ffmpeg() == registry.Status(
        status="ready", source="installed", version=FFMPEG_VERSION, path=computer.installed,
    )
    assert computer.started == [computer.installed]
    computer.download.assert_not_called()


def test_835_settings_file_path_wins_over_the_installed_copy(computer, tmp_path):
    own = tmp_path.resolve() / "own-ffmpeg"
    own.write_bytes(b"")
    computer.override.return_value = str(own)
    computer.programs = {computer.installed: 0, str(own): 0}
    status = ffmpeg_part.check_ffmpeg()
    assert (status.status, status.source, status.path) == ("ready", "system", str(own))
    assert computer.installed not in computer.started


@pytest.mark.parametrize("answer", [None, 1], ids=["missing", "broken"])
def test_835_unusable_installed_copy_falls_through_and_is_logged(computer, mocker, answer):
    log = mocker.patch.object(installed.logger, "error")
    computer.programs = {computer.installed: answer, ON_PATH: 0}
    computer.which.return_value = ON_PATH
    assert ffmpeg_part.check_ffmpeg().path == ON_PATH
    computer.download.assert_not_called()
    assert computer.installed in map(str, log.call_args.args)

    computer.which.return_value = None
    assert ffmpeg_part.check_ffmpeg() == DOWNLOADED


def test_835_installed_copy_that_only_times_out_fails_without_a_download(computer):
    computer.which.return_value = ON_PATH
    computer.programs = {computer.installed: "timeout", ON_PATH: 0}
    status = ffmpeg_part.check_ffmpeg()
    assert (status.status, status.error) == ("failed", "verify_runs_timed_out")
    computer.download.assert_not_called()


def test_852_the_docker_image_names_its_own_copy_which_is_used_before_the_path(computer, monkeypatch):
    """The image runs from source; its environment names the folder."""
    monkeypatch.delattr(sys, "frozen")
    monkeypatch.setenv(installed.INSTALLED_FFMPEG_DIR_ENV, str(Path(computer.installed).parent))
    computer.which.return_value = ON_PATH
    computer.programs = {computer.installed: 0, ON_PATH: 0}
    status = ffmpeg_part.check_ffmpeg()
    assert (status.status, status.source, status.path) == ("ready", "installed", computer.installed)
    computer.download.assert_not_called()


def test_852_an_installed_sethlans_ignores_the_folder_named_for_the_image(computer, monkeypatch, tmp_path):
    other = tmp_path / "other"
    monkeypatch.setenv(installed.INSTALLED_FFMPEG_DIR_ENV, str(other))
    computer.programs = {computer.installed: 0, str(other / ffmpeg_binary_name()): 0}
    assert ffmpeg_part.check_ffmpeg().path == computer.installed


def test_835_from_source_the_installed_step_is_skipped(computer, monkeypatch):
    monkeypatch.delattr(sys, "frozen")
    computer.which.return_value = ON_PATH
    computer.programs = {computer.installed: 0, ON_PATH: 0}
    assert ffmpeg_part.check_ffmpeg().path == ON_PATH
    assert computer.installed not in computer.started
