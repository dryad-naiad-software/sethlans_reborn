# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Reading a scene from a ``.blend`` file or a zip entry (Blender scenes
SC-RD-3 to SC-RD-7).

``read_blend_file`` reads a ``.blend`` asset. ``read_zip_entry`` runs the
scene-zip rules again (SC-ZIP-2), opens the chosen entry with
``ZipFile.open`` and reads it; the entry is then read to its end, so its
CRC is checked, and too many or too few bytes for the entry fail the read.
Both return a ``SceneRead``: the SC-RD-6 values, the external paths (the
data blocks', then the sequencer strips', SC-RD-11; each file once), the
zip's file entries (``None`` for a ``.blend``), the reads that fell past a
kept prefix, and what SC-RD-8 needs besides the values (the camera rule, what
the kept budget dropped, and the strip paths that could not be checked).
Both take one ``Deadline`` for the whole read; error texts name an
exception's class only, never a path.
"""
import os
import time
import zipfile
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from shared.archive_rules.limits import SCENE_MAX_UNCOMPRESSED
from shared.archive_rules.scene_zip import open_scene_zip
from shared.blend_reader.blocks import read_blocks
from shared.blend_reader.errors import BlendReadError
from shared.blend_reader.external import ExternalPath, collect, unique
from shared.blend_reader.limits import Deadline, ReaderLimits
from shared.blend_reader.scene import SceneReader
from shared.blend_reader.sdna import Accessor
from shared.blend_reader.source import CHUNK, open_source
from shared.blend_reader.strips import strip_paths

Clock = Callable[[], float]


@dataclass
class SceneRead:
    values: dict
    paths: List[ExternalPath]
    entries: Optional[Tuple[str, ...]]
    misses: List[str]
    no_camera: bool = False
    partial: bool = False
    dropped_files: int = 0
    unchecked: int = 0  # strip paths that could not be checked (SC-RD-11)


class _Counted:
    """Counts the raw bytes read from a zip entry."""

    def __init__(self, stream):
        self._stream = stream
        self.count = 0

    def read(self, size: int = -1) -> bytes:
        data = self._stream.read(size)
        self.count += len(data)
        return data


def read_source(raw, limits: ReaderLimits, deadline: Deadline, plain_size: Optional[int] = None) -> SceneRead:
    """The scene in the ``.blend`` bytes of ``raw``."""
    result = read_blocks(open_source(raw, limits.max_decompressed, plain_size, deadline), limits, deadline)
    acc = Accessor(result.dna)
    reader = SceneReader(result, acc, limits.list_steps)
    strips = strip_paths(result, acc, limits, deadline)
    paths = unique(collect(acc, result.externals) + strips.paths)  # a clip and a strip of one file: once
    return SceneRead(values=reader.values(), paths=paths, entries=None,
                     misses=acc.misses, no_camera=reader.no_camera(), partial=reader.partial(),
                     dropped_files=reader.dropped_files(), unchecked=strips.unchecked)


def read_blend_file(path, limits: ReaderLimits = ReaderLimits(), clock: Clock = time.monotonic,
                    deadline: Optional[Deadline] = None) -> SceneRead:
    deadline = deadline or Deadline(limits.seconds, clock)
    with open(path, 'rb') as handle:
        return read_source(handle, limits, deadline, plain_size=os.fstat(handle.fileno()).st_size)


def _drain(counted: _Counted, deadline: Deadline) -> None:
    while True:
        deadline.check()
        if not counted.read(CHUNK):
            return


def _read_entry(zf: zipfile.ZipFile, info: zipfile.ZipInfo, limits: ReaderLimits, deadline: Deadline) -> SceneRead:
    try:
        with zf.open(info) as stream:
            counted = _Counted(stream)
            scene = read_source(counted, limits, deadline)
            _drain(counted, deadline)
    except (zipfile.BadZipFile, EOFError, OSError, ValueError) as exc:
        raise BlendReadError(f"damaged zip entry ({type(exc).__name__})") from exc
    if counted.count != info.file_size:
        raise BlendReadError("the zip entry holds more or fewer bytes than it declares")
    return scene


def read_zip_entry(path, blend_path: str, limits: ReaderLimits = ReaderLimits(),
                   clock: Clock = time.monotonic, deadline: Optional[Deadline] = None) -> SceneRead:
    """The scene in entry ``blend_path`` of the scene zip at ``path``."""
    deadline = deadline or Deadline(limits.seconds, clock)
    zf, scan = open_scene_zip(path, SCENE_MAX_UNCOMPRESSED)
    with zf:
        match = [entry for entry in scan.entries if not entry.is_dir and entry.relpath == blend_path]
        if not match:
            raise BlendReadError("the chosen .blend is not in the zip")
        scene = _read_entry(zf, match[0].info, limits, deadline)
    scene.entries = scan.file_relpaths
    return scene
