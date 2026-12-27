# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Driver, layer and sound settings and start-up scripts a project left in the farm profile (#749, UL-ISO-4).

The farm profile outlives a job, and on Linux the graphics loader, the
drivers and the sound library read settings from the home folder in it: a
Vulkan layer or a driver option that one project's code put there would work
on every later project. So would a Python script in the folder of Documents
from which every editor start runs ``init_unreal.py``. ``remove(P, trash)``
takes away what the system's ``left_behind`` list names (nothing on Windows).
It runs with the profile's config check before each start, and has to run
before anything else that opens a graphics card in the profile's environment.

A link is moved as a link, on the way to a listed name too; nothing is
followed. What was found goes to ``CACHE_DIR/trash`` first, so a file that
cannot be deleted is out of the way all the same. A folder without write
permission cannot be moved (its ``..`` changes), nor can anything in one; such
folders of our own are opened for the worker and the move is tried once more.
Nor can the worker look into a folder a project has closed to everybody:
``open_way`` opens those on the way first.
"""
import fnmatch
import logging
import os
import stat
from pathlib import Path
from typing import List, Optional

from sethlans_worker_agent.project_archive import fs_safe
from sethlans_worker_agent.unreal_executor import system_table

logger = logging.getLogger(__name__)


def _open_for_us(path: Path) -> bool:
    """Give the worker back its rights on ``path``; False unless that is a real folder of its own."""
    try:
        fs_safe.check_owned_dir(path)
    except OSError:
        return False  # a file, a link or somebody else's
    os.chmod(fs_safe.long_path(path), 0o700)
    return True


def open_way(profile, parts: system_table.Parts) -> None:
    """``_open_for_us`` for ``profile`` and each folder below it down to ``parts``, up to the first that is not."""
    path = Path(profile)
    for part in parts:
        if not _open_for_us(path):
            return
        path = path / part
    _open_for_us(path)


def _found(profile: Path, parts: system_table.Parts) -> List[Path]:
    """What to move for one entry of the list: the named things, or a link on the way to them."""
    open_way(profile, parts[:-1])
    folder = profile
    for part in parts[:-1]:
        folder = folder / part
        try:
            st = fs_safe.lstat(folder)
        except FileNotFoundError:
            return []
        if fs_safe.is_reparse(st):
            return [folder]
        if not stat.S_ISDIR(st.st_mode):
            return []
    try:
        names = os.listdir(fs_safe.long_path(folder))
    except FileNotFoundError:
        return []
    return [folder / name for name in sorted(names) if fnmatch.fnmatchcase(name, parts[-1])]


def _move(path: Path, trash_dir) -> Optional[Path]:
    moved = fs_safe.move_aside(path, trash_dir)
    if moved is None:
        _open_for_us(path.parent)
        _open_for_us(path)
        moved = fs_safe.move_aside(path, trash_dir)
    return moved


def remove(profile, trash_dir) -> str:
    """Remove them; returns ``''``, or why something is still there (nothing may start then). Never raises."""
    try:
        for parts in system_table.current().left_behind:
            for path in _found(Path(profile), parts):
                moved = _move(path, trash_dir)
                if moved is None:
                    if not fs_safe.lexists(path):
                        continue  # another start or the card map's thread took it at the same moment
                    return f"could not move {path} to trash"
                fs_safe.remove_tree(moved)  # best effort; recovery clears trash/ otherwise
                logger.warning("Farm profile: removed %s, which a project left behind.", '/'.join(parts))
    except OSError as exc:
        return f"could not look for settings a project left behind: {exc}"
    return ''
