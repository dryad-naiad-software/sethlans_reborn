# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Check the FFmpeg and the phone code picture of the installed, running Sethlans (issue #835).

Called by ``install_check_win_run.ps1`` and ``install_check_linux_run.sh`` on
the installed files, so after signing and after the installer, and by
``tools/manager_boot_smoke.sh`` inside the manager's container (#852):

- the licence text and the notice lie beside the program, and every account
  can start it,
- the manager uses that program and downloaded none,
- that program makes a readable video with every preset,
- setting up a phone code answers its picture, so that library came along too.

Needs ``manager/requirements.txt``. Exit 0 when all of it holds, else 1.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _install_smoke_ffmpeg import AdminSession, FFmpegCheckFailed, check_running_manager  # noqa: E402
from _install_smoke_second_step import SecondStepCheckFailed, check_second_step  # noqa: E402
from check_bundled_ffmpeg import CheckFailed, bundled_program, check_files  # noqa: E402
from check_ffmpeg_encodes import EncodeFailed  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--url", required=True, help="the manager, e.g. https://127.0.0.1:8080")
    parser.add_argument("--username", required=True)
    parser.add_argument("--password-file", type=Path, required=True)
    place = parser.add_mutually_exclusive_group(required=True)
    place.add_argument("--bundle", type=Path, help="the installed bin/manager folder")
    place.add_argument("--program", type=Path, help="the FFmpeg program itself, where there is no bundle")
    parser.add_argument("--manager-data", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        program = args.program or bundled_program(args.bundle)
        check_files(program)
        password = args.password_file.read_text(encoding="utf-8").strip("\r\n")
        check_running_manager(args.url, args.username, password, program, args.manager_data)
    except (CheckFailed, FFmpegCheckFailed, EncodeFailed, OSError, subprocess.SubprocessError) as exc:
        print(f"ERROR    FFmpeg: {exc}")
        return 1
    try:
        check_second_step(AdminSession(args.url, args.username, password), password)
    except (SecondStepCheckFailed, FFmpegCheckFailed) as exc:
        print(f"ERROR    phone code: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
