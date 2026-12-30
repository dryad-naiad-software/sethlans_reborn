# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Check the FFmpeg inside a built manager bundle (issue #835).

    python tools/check_bundled_ffmpeg.py dist/manager --fetched .venv-build/ffmpeg

The licence text and the notice must lie beside the program, and every
account must be able to start it (Linux, macOS). Then:

* Windows and Linux: the program must be byte for byte the fetched one, so
  nothing on the way changed it. Run it before the programs are signed.
* macOS: PyInstaller rewrites and signs the program, so it is compared by
  what it must be: built for Apple Silicon only, with an intact signature.
  Run it on the finished ``Sethlans.app``.

Exit 0 when all of it holds, else 1 with the reason. Does not start FFmpeg.
"""

from __future__ import annotations

import argparse
import filecmp
import os
import platform
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
for _entry in (str(REPO_ROOT / "manager"), str(REPO_ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from tools.ffmpeg_notice import NOTICE_NAME  # noqa: E402
from workers.services.parts_check.ffmpeg_download_pkg.constants import ffmpeg_binary_name  # noqa: E402
from workers.services.parts_check.ffmpeg_download_pkg.installed import INSTALLED_FFMPEG_FOLDER  # noqa: E402
from workers.services.parts_check.ffmpeg_download_pkg.locate import get_ffmpeg_binary  # noqa: E402

LICENCE_NAME = "COPYING.GPLv3"
MAC_ARCH = "arm64"  # the DMG is for Apple Silicon
TOOL_TIMEOUT_S = 120


class CheckFailed(Exception):
    """The bundle does not hold FFmpeg the way it must."""


def _run(cmd: list[str]) -> str:
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=TOOL_TIMEOUT_S)
    if result.returncode != 0:
        raise CheckFailed(f"{cmd[0]} exited {result.returncode}: {result.stderr.strip()}")
    return result.stdout


def check_mac_program(program: Path) -> None:
    archs = _run(["lipo", "-archs", str(program)]).split()
    if archs != [MAC_ARCH]:
        raise CheckFailed(f"{program} is built for {archs}, not for {MAC_ARCH} only")
    _run(["codesign", "--verify", "--strict", str(program)])


def check_same_as_fetched(program: Path, fetched_dir: Path) -> None:
    fetched = get_ffmpeg_binary(fetched_dir)
    if fetched is None:
        raise CheckFailed(f"no FFmpeg in {fetched_dir}; run tools/fetch_ffmpeg.py")
    if not filecmp.cmp(fetched, program, shallow=False):
        raise CheckFailed(f"{program} is not the fetched {fetched}")


def bundled_program(bundle: Path) -> Path:
    """Where FFmpeg lies in the manager's program folder ``bundle``."""
    return bundle / "_internal" / INSTALLED_FFMPEG_FOLDER / ffmpeg_binary_name()


def check_files(bundle: Path) -> None:
    """Program, licence and notice are there, and every account can start the program."""
    program = bundled_program(bundle)
    folder = program.parent
    for path in (program, folder / LICENCE_NAME, folder / NOTICE_NAME):
        if not path.is_file() or not path.stat().st_size:
            raise CheckFailed(f"{path} is missing or empty")
    if os.name == "posix" and program.stat().st_mode & 0o555 != 0o555:
        raise CheckFailed(f"{program} cannot be started by every account")


def check(bundle: Path, fetched_dir: Path) -> None:
    check_files(bundle)
    program = bundled_program(bundle)
    if platform.system() == "Darwin":
        check_mac_program(program)
    else:
        check_same_as_fetched(program, fetched_dir)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="check_bundled_ffmpeg.py", description="Check the FFmpeg in a manager bundle.")
    parser.add_argument("bundle", type=Path, help="the manager's program folder, e.g. dist/manager")
    parser.add_argument("--fetched", type=Path, required=True, help="the folder tools/fetch_ffmpeg.py filled")
    args = parser.parse_args(argv)
    try:
        check(args.bundle, args.fetched)
    except (CheckFailed, OSError, subprocess.SubprocessError) as exc:
        print(f"ERROR    {exc}")
        return 1
    print(f"OK       FFmpeg with licence and notice in {args.bundle}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
