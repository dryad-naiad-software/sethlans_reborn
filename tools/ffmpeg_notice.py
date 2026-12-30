# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The notice that lies beside the FFmpeg program we pass on (issues #835, #852).

The installers and the manager's Docker image hand out FFmpeg under the GNU
GPL version 3 or later, so they must say what it is and where its source is. :func:`notice_text` writes that
from the pin, its source reference (``FFMPEG_SOURCES``, beside the pins) and
the program's own ``-version`` output, so it cannot go stale.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
for _entry in (str(REPO_ROOT / "manager"), str(REPO_ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from workers.services.parts_check.ffmpeg_download_pkg.constants import (  # noqa: E402
    FFMPEG_SHA256, FFMPEG_SOURCES, FFMPEG_URLS, SourceReference,
)

NOTICE_NAME = "NOTICE.txt"

# The licence below is only true for a program configured this way.
NEEDED_FLAGS = {"--enable-gpl", "--enable-version3"}
FORBIDDEN_FLAG = "--enable-nonfree"  # such a program may not be passed on

# What our build changes in the program, by system.
CHANGES = {
    "windows": "unchanged except for signing",
    "macos": "unchanged except for library paths in its header and signing",
    "linux": "unchanged",
}


class NoticeError(Exception):
    """The notice cannot be written truthfully."""


def source_of(url: str) -> SourceReference:
    """The source reference of the release that ``url`` was pinned from."""
    for release, reference in FFMPEG_SOURCES.items():
        if f"/{release}/" in url:
            return reference
    raise NoticeError(f"no source reference for {url}; add its release to FFMPEG_SOURCES")


def _described(version_output: str) -> tuple[str, str, str]:
    """``(version, copyright line, configuration line)`` from ``ffmpeg -version``."""
    head = re.search(r"^ffmpeg version (\S+) (Copyright .+)$", version_output, re.MULTILINE)
    configuration = re.search(r"^configuration: .+$", version_output, re.MULTILINE)
    if head is None or configuration is None:
        raise NoticeError("ffmpeg -version did not answer with a version and a configuration line")
    flags = set(configuration.group().split())
    if FORBIDDEN_FLAG in flags or not NEEDED_FLAGS <= flags:
        raise NoticeError(f"this FFmpeg is not under the GPL version 3: {configuration.group()}")
    return head.group(1), head.group(2).strip(), configuration.group().strip()


def notice_text(platform_id: str, version_output: str) -> str:
    """The notice for the pinned program of ``platform_id``, which answered ``version_output``."""
    url = FFMPEG_URLS[platform_id]
    source = source_of(url)
    version, copyright_line, configuration = _described(version_output)
    changes = CHANGES[platform_id.split("-")[0]]
    remark = f"{source.remark}\n" if source.remark else ""
    return f"""FFmpeg
{copyright_line}

Sethlans uses FFmpeg to make videos. It is a separate program, not a part of
Sethlans, and is passed on here {changes}.

Licence: GNU General Public License, version 3 or later. The full text is in
COPYING.GPLv3 beside this file. The libraries built into the program (see the
configuration below) are the work of their own authors.

Version: {version}
{configuration}

Downloaded from: {url}
SHA-256 of that archive: {FFMPEG_SHA256[platform_id]}

Source code
FFmpeg: {source.ffmpeg}
Build scripts, with the libraries and their versions: {source.build_scripts}
{remark}"""
