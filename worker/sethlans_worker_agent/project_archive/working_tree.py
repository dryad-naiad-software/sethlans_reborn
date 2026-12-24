# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
"Tree" mode of the per-job working copy, for Blender scenes (Blender scenes
SC-WK-3 step 5).

``materialize_tree`` builds ``w/<key16>-j<job_id>/`` from an entry's whole
``tree/`` with ``working_copy``'s own machinery (root choice with the
``trash/`` rename and suffixes, reserved copies, the hard-link fallback):

* files are **hard-linked** by default, so they share the entry's
  read-only attribute and a write through a link fails;
* files Blender may rewrite in place are **copied, writable**: anything
  under a folder whose name starts with ``blendcache_`` (point caches,
  ``PTCACHE_PATH``) or ``cache_fluid`` (fluid domain caches), and any
  ``*.bphys`` file (``PTCACHE_EXT``) or ``*.oso`` file (Cycles compiles an
  OSL script node's ``.oso`` next to its ``.osl``). Names are compared
  case-insensitively, so a case-insensitive file system can never link
  one. A renamed fluid cache folder is not recognised (a known limit);
* ``mode='copy'`` copies everything (the scene cache's copy mode, when the
  ignore-read-only delete is not supported);
* a failed ``os.link`` falls back to copying the rest, its bytes reserved
  first (FR-PA-14).

**Windows path length (Blender review B1).** On Windows, before anything is
linked or copied, the longest absolute path of the work copy (its root
joined with every file and folder of the entry, which covers the
``.blend``'s folder, Blender's ``cwd``) must be under 260 characters.
``blender.exe`` has no ``longPathAware`` manifest entry, so it cannot open
anything longer, whatever ``LongPathsEnabled`` says: this check is never
waived. A longer path raises ``ScenePathTooLongError``; its message names
only the length and the zip-relative path (SC-WK-5).

The walk of ``tree/`` never follows a link (``fs_safe.walk_tree``).
"""
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from sethlans_worker_agent.project_archive import fs_safe
from sethlans_worker_agent.project_archive import working_copy as wc
from sethlans_worker_agent.project_archive.abort import NEVER, Abort
from sethlans_worker_agent.project_archive.errors import WorkingCopyError
from sethlans_worker_agent.project_archive.layout import CacheLayout, key16

CACHE_DIR_PREFIXES = ('blendcache_', 'cache_fluid')  # PTCACHE_PATH; fluid domain cache folders
CACHE_FILE_SUFFIXES = ('.bphys', '.oso')             # PTCACHE_EXT; compiled OSL shaders
BLENDER_PATH_LIMIT = 259  # longest absolute path blender.exe can open on Windows (MAX_PATH - 1)
MESSAGE_PATH_CHARS = 200
ON_WINDOWS = sys.platform == 'win32'


class ScenePathTooLongError(WorkingCopyError):
    """The work copy would hold a path Blender cannot open on Windows (SC-WK-3 step 5)."""

    def __init__(self, length: int, relpath: str):
        self.length, self.relpath = length, relpath
        super().__init__(f"Scene path too long for Blender on Windows ({length} characters, "
                         f"limit {BLENDER_PATH_LIMIT}): {relpath[:MESSAGE_PATH_CHARS]}")


@dataclass(frozen=True)
class WorkTree:
    root: Path
    mode: str  # 'hardlink' | 'copy' | 'copy(fallback)'
    files: int
    seconds: float


def is_blender_cache(relpath: str) -> bool:
    """True for files Blender may rewrite in place: copied, never linked (SC-WK-3)."""
    parts = [part.lower() for part in relpath.split('/')]
    if parts[-1].endswith(CACHE_FILE_SUFFIXES):
        return True
    return any(part.startswith(CACHE_DIR_PREFIXES) for part in parts[:-1])


def work_name(sha256: str, job_id: int) -> str:
    return f"{key16(sha256)}-j{int(job_id)}"


def check_path_length(root: Path, relpaths: Iterable[str], windows: bool) -> None:
    """Raise ``ScenePathTooLongError`` when ``root/<relpath>`` reaches 260 characters on Windows.

    Never waived, not even with ``LongPathsEnabled`` on (Blender review B1).
    """
    if not windows:
        return
    base = len(os.path.abspath(os.fspath(root))) + 1
    longest = max(relpaths, key=len, default='')
    if longest and base + len(longest) > BLENDER_PATH_LIMIT:
        raise ScenePathTooLongError(base + len(longest), longest)


def materialize_tree(layout: CacheLayout, tree: Path, *, sha256: str, job_id: int, mode: str = 'hardlink',
                     reserve: Callable[[int], object], abort: Abort = NEVER,
                     link: Callable = os.link) -> WorkTree:
    """Build the job's work copy of the whole ``tree``; see the module docstring."""
    started = time.monotonic()
    listing = fs_safe.walk_tree(tree)
    sources = {rel: Path(tree).joinpath(*rel.split('/')) for rel in listing.files}
    plan = wc._Plan(stem='', sources=sources, forced_copies=set(), dirs=list(listing.dirs))
    root = wc._choose_root(layout, work_name(sha256, job_id))
    check_path_length(root, [*listing.files, *listing.dirs], ON_WINDOWS)
    wc._mkdirs(root)
    for rel in plan.dirs:
        wc._mkdirs(root.joinpath(*rel.split('/')))
    try:
        used = wc._write(plan, root, mode, reserve, abort, link, copy_rule=is_blender_cache,
                         label='scene work copy')
    except BaseException:
        wc.remove_root(root, layout)
        raise
    return WorkTree(root=root, mode=used, files=len(sources), seconds=time.monotonic() - started)


def set_aside(work: WorkTree, layout: CacheLayout) -> bool:
    """Only rename the work copy into ``trash/``, which recovery empties at the next start (issue #690)."""
    return fs_safe.move_aside(work.root, layout.trash) is not None


def remove_tree_copy(work: WorkTree, layout: CacheLayout) -> bool:
    """Rename the work copy into ``trash/`` and delete it; links go without touching their attribute."""
    return wc.remove_root(work.root, layout)
