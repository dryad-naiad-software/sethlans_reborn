# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Look inside a pinned FFmpeg archive (``check_ffmpeg_pins.py``, issue #611).

The manager finds the binary in the extracted archive by its file name, and
at each start compares it with the member of the same path in the kept
archive. That member must be a regular file: a link has no bytes to
compare, so the manager would download again on every start.

Nothing is extracted. Standard library only.
"""

from __future__ import annotations

import lzma
import stat
import tarfile
import zipfile
from pathlib import PurePosixPath

MAX_MEMBERS = 10_000
MAX_UNPACKED_BYTES = 4 * 1024 * 1024 * 1024  # declared sizes, all members


class ArchiveError(Exception):
    """The archive does not hold the binary the way the manager needs it."""


def binary_name_for(platform_id: str) -> str:
    return "ffmpeg.exe" if platform_id.startswith("windows") else "ffmpeg"


def _bounded(members, size_of):
    """Yield ``members``, stopping with an error past either limit."""
    total = 0
    for count, member in enumerate(members, 1):
        total += size_of(member)
        if count > MAX_MEMBERS or total > MAX_UNPACKED_BYTES:
            raise ArchiveError("archive is larger than the inspection limits")
        yield member


def _zip_kind(info: zipfile.ZipInfo) -> str | None:
    """None for a regular file, else what the entry is."""
    mode = info.external_attr >> 16  # Unix mode; 0 when made without one
    if stat.S_ISLNK(mode):
        return "a symbolic link"
    return None if stat.S_IFMT(mode) in (0, stat.S_IFREG) else "not a regular file"


def _tar_kind(info: tarfile.TarInfo) -> str | None:
    if info.issym():
        return "a symbolic link"
    if info.islnk():
        return "a hard link"
    return None if info.isreg() else "not a regular file"


def _zip_entries(archive, name: str):
    """``(path, kind)`` of every non-folder entry called ``name``."""
    with zipfile.ZipFile(archive) as zf:
        for info in _bounded(zf.infolist(), lambda i: i.file_size):
            if not info.is_dir() and PurePosixPath(info.filename).name == name:
                kind = _zip_kind(info)
                if info.filename != PurePosixPath(info.filename).as_posix():
                    kind = "stored under a path the manager cannot look up"
                yield info.filename, kind


def _tar_entries(archive, name: str):
    with tarfile.open(fileobj=archive, mode="r:xz") as tar:
        for info in _bounded(tar, lambda i: i.size):
            if not info.isdir() and PurePosixPath(info.name).name == name:
                yield info.name, _tar_kind(info)


def regular_binary_member(archive, url: str, platform_id: str) -> str:
    """Path of the FFmpeg binary in the open ``archive`` downloaded from ``url``.

    Raises ``ArchiveError`` when there is none, when any entry of that name
    is not a regular file or repeats a path, or when the archive cannot be
    read.
    """
    name = binary_name_for(platform_id)
    entries = _zip_entries if url.endswith(".zip") else _tar_entries
    archive.seek(0)
    try:
        found = list(entries(archive, name))
    except (OSError, EOFError, ValueError, zipfile.BadZipFile, tarfile.TarError, lzma.LZMAError) as exc:
        raise ArchiveError(f"cannot read the archive: {exc}") from exc
    if not found:
        raise ArchiveError(f"no file named {name} in the archive")
    seen = set()
    for path, kind in found:
        if kind is not None:
            raise ArchiveError(f"{path} is {kind}")
        if PurePosixPath(path) in seen:
            raise ArchiveError(f"{path} is in the archive twice")
        seen.add(PurePosixPath(path))
    return found[0][0]
