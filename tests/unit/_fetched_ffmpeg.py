# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A small stand-in for the fetched FFmpeg, pinned for the length of a test (issue #835)."""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path

from workers.services.parts_check.ffmpeg_download_pkg import constants

VERSION_OUTPUT = (
    "ffmpeg version n8.1.3-test Copyright (c) 2000-2026 the FFmpeg developers\n"
    "built with gcc 15\n"
    "configuration: --enable-gpl --enable-version3 --enable-libx264\n"
)


def put_fetched_ffmpeg(folder: Path) -> Path:
    """Put a program with its kept archive into ``folder``, as the download does. Returns the program."""
    folder.mkdir(parents=True)
    program = folder / constants.ffmpeg_binary_name()
    program.write_bytes(b"the pinned program")
    program.chmod(0o755)
    with zipfile.ZipFile(folder / "source-archive.zip", "w") as archive:
        archive.write(program, program.name)
    return program


def pin(monkeypatch, folder: Path) -> None:
    """Make the archive in ``folder`` the pinned one."""
    platform_id = constants.get_platform_id()
    digest = hashlib.sha256((folder / "source-archive.zip").read_bytes()).hexdigest()
    url = f"https://example.invalid/{next(iter(constants.FFMPEG_SOURCES))}/ffmpeg.zip"
    monkeypatch.setitem(constants.FFMPEG_URLS, platform_id, url)
    monkeypatch.setitem(constants.FFMPEG_SHA256, platform_id, digest)
