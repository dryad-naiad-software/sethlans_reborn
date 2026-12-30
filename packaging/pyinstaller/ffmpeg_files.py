# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
The FFmpeg program and its licence files for the manager bundle (issue #835).

``tools/fetch_ffmpeg.py`` puts the pinned program and its notice into
``.venv-build/ffmpeg`` before the build. :func:`ffmpeg_entries` returns the
``Analysis`` entries that put them, with the licence text, into the folder
where the frozen manager looks (``INSTALLED_FFMPEG_FOLDER``).

The build stops when one of the three is missing, and when the program is
not the one of the pinned archive: the folder can still hold the program of
an earlier pin after a failed fetch.

Imported by module name from ``packaging/pyinstaller`` (like
``version_info``), so it must stay free of PyInstaller imports; the project
imports happen inside the function, with ``manager/`` and the project root
on ``sys.path``.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import List, Tuple

FETCHED_REL = Path(".venv-build") / "ffmpeg"
LICENCE_REL = Path("packaging") / "licenses" / "ffmpeg" / "COPYING.GPLv3"

Entries = List[Tuple[str, str]]


def ffmpeg_entries(project_root: Path) -> Tuple[Entries, Entries]:
    """Return the ``(binaries, datas)`` entries for FFmpeg, or stop the build."""
    for entry in (str(project_root / "manager"), str(project_root)):
        if entry not in sys.path:
            sys.path.insert(0, entry)
    from tools.ffmpeg_notice import NOTICE_NAME
    from workers.services.parts_check.ffmpeg_download_pkg.installed import INSTALLED_FFMPEG_FOLDER
    from workers.services.parts_check.ffmpeg_download_pkg.locate import get_ffmpeg_binary
    from workers.services.parts_check.ffmpeg_download_pkg.pinned_archive import matches_pinned_archive

    fetched = project_root / FETCHED_REL
    program = get_ffmpeg_binary(fetched)
    if program is None or not matches_pinned_archive(fetched, program):
        raise SystemExit(f"The pinned FFmpeg is not in {fetched}; run tools/fetch_ffmpeg.py --target-dir {fetched}")
    texts = (project_root / LICENCE_REL, fetched / NOTICE_NAME)
    for text in texts:
        if not text.is_file():
            raise SystemExit(f"{text} not found; FFmpeg may not be shipped without it.")
    return ([(str(program), INSTALLED_FFMPEG_FOLDER)],
            [(str(text), INSTALLED_FFMPEG_FOLDER) for text in texts])
