# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Read-only files of a Blender scene entry (Blender scenes SC-WK-3 step 4).

Before a scene entry is published, every file of its tree is set read-only
with ``os.chmod(path, stat.S_IREAD)``: the read-only attribute on Windows,
mode ``0400`` on POSIX. The attribute belongs to the file, so to all its
hard links: opening a work-copy link with ``wb``, ``r+b`` or ``ab`` fails
instead of changing the cache.

``seal`` runs before ``.complete.json`` is written, so each file's record
carries the attributes it has once sealed (Windows adds the read-only bit
to ``st_file_attributes``; ``chmod`` changes no size or modification
time). ``publish(..., read_only=True)`` then refuses a tree with any
writable file (``require_sealed``). Unreal entries are never sealed.
"""
import os
import stat
from typing import Iterable, Tuple

from sethlans_worker_agent.project_archive import fs_safe
from sethlans_worker_agent.project_archive.entry_record import CompleteRecord, tree_dir
from sethlans_worker_agent.project_archive.errors import ArchiveError
from sethlans_worker_agent.project_archive.fs_unlink import is_read_only
from sethlans_worker_agent.project_archive.safe_extract import FileRecord


def _path(tree, relpath: str) -> str:
    return os.path.join(os.fspath(tree), *relpath.split('/'))


def seal(tree, files: Iterable[FileRecord]) -> Tuple[FileRecord, ...]:
    """Make every file read-only; returns the records with their sealed ``mtime_ns`` and ``attrs``."""
    sealed = []
    for record in files:
        path = fs_safe.long_path(_path(tree, record.relpath))
        os.chmod(path, stat.S_IREAD)
        st = fs_safe.lstat(path)
        sealed.append(FileRecord(relpath=record.relpath, size=record.size, mtime_ns=st.st_mtime_ns,
                                 sha256=record.sha256, attrs=fs_safe.file_attrs(st)))
    return tuple(sealed)


def require_sealed(entry_dir, record: CompleteRecord) -> None:
    """Raise ``ArchiveError`` unless every file of the record is read-only on disk."""
    tree = tree_dir(entry_dir)
    for item in record.files:
        if not is_read_only(fs_safe.lstat(_path(tree, item.relpath))):
            raise ArchiveError(f"Scene cache file {item.relpath} is not read-only; not publishing it.")
