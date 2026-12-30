# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Fetch the pinned FFmpeg that goes into the installers and the manager's
Docker image (issues #835, #852).

    python tools/fetch_ffmpeg.py --target-dir .venv-build/ffmpeg

Run before ``packaging/pyinstaller/manager.spec``, and in a build stage of
``deploy/docker/manager/Dockerfile``. It uses the manager's own
download code, so there is one list of pins, one downloader and one checksum
check. A copy already there is kept only when it is still the program of the
pinned archive. Always fetches for the system it runs on, and starts the
program there: every installer is built on its own system, and the image's
stage runs on the platform the image is for.

Also writes ``NOTICE.txt`` beside it (``ffmpeg_notice``).

Exit 0 when the pinned program and its notice are there, else 1. After a
failure an older program may still lie in the folder; ``manager.spec``
checks it against the pin again and refuses it.
"""

from __future__ import annotations

import argparse
import logging
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
for _entry in (str(REPO_ROOT / "manager"), str(REPO_ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from shared.outside_env import outside_env  # noqa: E402
from tools.ffmpeg_notice import NOTICE_NAME, NoticeError, notice_text  # noqa: E402
from workers.services.parts_check.ffmpeg_download_pkg.constants import get_platform_id  # noqa: E402
from workers.services.parts_check.ffmpeg_download_pkg.install import download_and_install_bundled  # noqa: E402
from workers.services.parts_check.ffmpeg_download_pkg.locate import get_ffmpeg_binary  # noqa: E402
from workers.services.parts_check.ffmpeg_download_pkg.pinned_archive import matches_pinned_archive  # noqa: E402

VERSION_TIMEOUT_S = 120  # the first start can be slow while the system scans the file

logger = logging.getLogger("fetch_ffmpeg")


class FetchError(Exception):
    """The pinned FFmpeg could not be fetched."""


def fetch(target_dir: Path) -> Path:
    """The pinned program below ``target_dir``, downloaded unless it is already there."""
    kept = get_ffmpeg_binary(target_dir)
    if kept is not None and matches_pinned_archive(target_dir, kept):
        logger.info("Kept %s: it is the pinned program", kept)
        return kept
    status = download_and_install_bundled(target_dir)
    if status.status != "ready":
        raise FetchError(f"{status.error} (see the messages above)")
    return Path(status.path)


def write_notice(target_dir: Path, binary: Path) -> None:
    notice = target_dir / NOTICE_NAME
    notice.unlink(missing_ok=True)  # never leave an old one when this fails
    answer = subprocess.run([str(binary), "-version"], capture_output=True, text=True, encoding="utf-8",
                            timeout=VERSION_TIMEOUT_S, check=True, env=outside_env())
    notice.write_text(notice_text(get_platform_id(), answer.stdout), encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fetch_ffmpeg.py", description="Fetch the pinned FFmpeg for the installers.")
    parser.add_argument("--target-dir", type=Path, required=True, help="folder for the program, e.g. .venv-build/ffmpeg")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
    target_dir = args.target_dir.resolve()
    try:
        binary = fetch(target_dir)
        write_notice(target_dir, binary)
    except (FetchError, NoticeError, OSError, subprocess.SubprocessError) as exc:
        logger.error("FFmpeg is not ready for the installer: %s", exc)
        return 1
    logger.info("FFmpeg ready for the installer: %s", binary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
