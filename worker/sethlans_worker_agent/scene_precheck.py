# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The check of a guarded job's scene before Blender starts (UR-SC-4).

Blender reads linked libraries, whatever their file name or extension, and
evaluates the scene before any script of the worker can run. So the check
starts at the job's own ``.blend`` and follows its library paths, and theirs:
every file Blender would load is read, by content, with the shared scene
reader. Each library path is judged by ``shared.scene_path_rules`` before any
file is opened; a library that is missing, cannot be read or is not a Blender
file (plain, gzip or zstd header) refuses the job, as does any file or library
path that is not acceptable, naming the file and the item. A read that could
not look at every external file or strip (``dropped_files``, ``unchecked``)
refuses it too; a read that dropped only object data does not. Files already
seen are not read again, so loops end, and one time limit covers the whole
check. No path is opened or resolved before its text is accepted.
"""
import os
import time
from pathlib import Path
from typing import Optional

from shared.blend_reader import read_blend_file
from shared.blend_reader.external import ELEMENTS, PACKED_LIBRARY_REASON
from shared.blend_reader.text import Cleaned
from shared.scene_path_rules import lexical_parts

FIX = ("Set it to a path relative to the scene, starting with //, inside the scene's folder, "
       "or pack the file into the .blend.")
TIME_LIMIT = 120.0  # seconds, for the whole check
MAGICS = (b'BLENDER', b'\x1f\x8b', b'\x28\xb5\x2f\xfd')


def _reason(path: str, base: tuple) -> Optional[str]:
    if isinstance(path, Cleaned):
        return "it held a character that is not allowed in a path"
    try:
        lexical_parts(path, base)
    except ValueError as exc:
        return str(exc)
    return None


def _is_blend_file(path: Path) -> bool:
    with open(path, 'rb') as handle:
        head = handle.read(8)
    return head.startswith(MAGICS)


def _inside(root: Path, parts: tuple) -> Optional[Path]:
    """The file for ``parts`` when it exists inside ``root`` (links included), else ``None``."""
    target = root.joinpath(*parts)
    real_root = os.path.realpath(root)
    try:
        real = os.path.realpath(target)
        if os.path.commonpath((real_root, real)) != real_root or not os.path.isfile(real):
            return None
    except (OSError, ValueError):
        return None
    return target


def _check_file(root: Path, parts: tuple, queue: list, seen: set) -> Optional[str]:
    name = '/'.join(parts)
    path = _inside(root, parts)
    if path is None:
        return f"{name}: the file is missing or leads out of the scene's folder. {FIX}"
    try:
        if not _is_blend_file(path):
            return f"{name}: it is not a Blender file."
        scene = read_blend_file(path)
    except Exception as exc:  # a file the reader cannot read is never passed on to Blender
        return f"{name}: the scene check could not read it ({type(exc).__name__})."
    if scene.dropped_files or scene.unchecked:
        return f"{name}: the scene could not be checked completely; pack its files into the .blend or simplify the scene."
    return _follow(scene, name, parts[:-1], queue, seen)


def _follow(scene, name, base, queue, seen) -> Optional[str]:
    """Judge every path of one read; queue its libraries."""
    for item in scene.paths:
        if item.packed:
            return f"{name}: library {ascii(item.path)}: {PACKED_LIBRARY_REASON}."
        for text in (item.elements if item.match == ELEMENTS else (item.path,)):
            reason = _reason(text, base)
            if reason:
                return f"{name}: {item.kind} {ascii(text)}: {reason}. {FIX}"
        if item.kind == 'library':
            target = lexical_parts(item.path, base)
            if target not in seen:
                seen.add(target)
                queue.append(target)
    return None


def check(work_root, blend_path) -> Optional[str]:
    """The job error for a scene the guard refuses, or ``None``.

    Raises:
        ValueError: ``work_root`` or ``blend_path`` is empty, or the scene is not in the work copy.
    """
    if not work_root or not blend_path:
        raise ValueError("The scene guard applies to this job but its work copy folder is not known.")
    root = Path(work_root)
    try:
        start = Path(blend_path).relative_to(root).parts
    except ValueError:
        raise ValueError("The scene file is not in the job's work copy.") from None
    deadline = time.monotonic() + TIME_LIMIT
    queue, seen = [start], {start}
    while queue:
        if time.monotonic() > deadline:
            return "The scene check ran out of time; pack the scene's libraries into the .blend."
        problem = _check_file(root, queue.pop(), queue, seen)
        if problem:
            return problem
    return None
