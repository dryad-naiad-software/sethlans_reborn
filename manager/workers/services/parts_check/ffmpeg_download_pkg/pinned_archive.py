# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Check an installed FFmpeg binary against the pinned archive (issue #611).

The install keeps the downloaded archive inside the install dir. On each
start the archive must still have the SHA-256 pinned in ``constants``
(which ships with the manager, not in the data folder), and the binary
must have the same bytes as its member in that archive. A digest recorded
next to the binary would not do: whatever can replace the binary can
rewrite the record too.

Not covered: a binary replaced after the check, while the manager runs.
"""

from __future__ import annotations

import hashlib
import logging
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

from .constants import FFMPEG_SHA256, FFMPEG_URLS, get_platform_id

logger = logging.getLogger(__name__)


def archive_name(url: str) -> str:
    """File name under which the install dir keeps the archive of ``url``."""
    return "source-archive" + (".zip" if url.endswith(".zip") else ".tar.xz")


def _digest(stream) -> str:
    return hashlib.file_digest(stream, "sha256").hexdigest()


def _member_digest(archive, name: str, member: str) -> str:
    """SHA-256 of the regular file ``member`` in the open ``archive`` called ``name``.

    ``KeyError`` when there is no such file.
    """
    if name.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf, zf.open(member) as stream:
            return _digest(stream)
    found = None
    with tarfile.open(fileobj=archive, mode="r:xz") as tar:
        for info in tar:
            if PurePosixPath(info.name) != PurePosixPath(member):
                continue
            found = None  # a path stored twice: extraction keeps the last entry
            if info.isreg():
                with tar.extractfile(info) as stream:
                    found = _digest(stream)
    if found is None:
        raise KeyError(member)
    return found


def matches_pinned_archive(install_dir: Path, binary: Path) -> bool:
    """True only when ``binary`` is the file the pinned archive holds there.

    Anything that cannot be checked (no pin for this platform, no kept
    archive, a wrong or unreadable archive, a link, a file the archive
    does not have) is False, so the caller downloads again.
    """
    platform_id = get_platform_id()
    if platform_id is None:
        return False
    archive = install_dir / archive_name(FFMPEG_URLS[platform_id])
    try:
        if binary.is_symlink():
            return False
        # Hashed and read through one handle, so it cannot be swapped between the two.
        with open(archive, "rb") as handle:
            if _digest(handle) != FFMPEG_SHA256[platform_id].lower():
                logger.warning("%s does not have the pinned SHA-256", archive)
                return False
            handle.seek(0)
            expected = _member_digest(handle, archive.name, binary.relative_to(install_dir).as_posix())
        with open(binary, "rb") as stream:
            return _digest(stream) == expected
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, tarfile.TarError):
        logger.warning("Could not check %s against the pinned archive", binary, exc_info=True)
        return False
