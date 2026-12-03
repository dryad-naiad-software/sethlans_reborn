# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``scene_info.warnings`` (Blender scenes SC-RD-8, SC-RD-5).

``min_blender`` newer than the project's version gives no warning: job
creation refuses it instead (SC-UP-6, ``needs_newer_blender``). The other
warnings, in this order: ``saved_with`` newer than the project while
``min_blender`` is within it; an engine Sethlans does not render; a
negative current frame; no camera (``ReadNotes.no_camera``, Blender's own
rule, see ``scene.SceneReader.no_camera``); missing external files;
external files the kept budget or the strip caps left unchecked (SC-RD-11);
settings the budget left unread. The 2.7x engines map to Eevee and give
no engine warning (D10).
"""
from dataclasses import dataclass
from typing import List, Optional

from shared.blend_reader.versions import is_newer

MAX_WARNINGS = 20


@dataclass(frozen=True)
class ReadNotes:
    """What the read found beyond the ``scene_info`` values."""
    no_camera: bool = False      # no camera, no camera object, no sequencer strips
    partial: bool = False        # a scene, global, object or ID-property prefix was dropped
    unchecked_files: int = 0     # external files dropped by the budget or not compared, strip shortfalls


def needs_newer_blender(info: dict, version: Optional[str]) -> bool:
    """``True`` when the scene's ``min_blender`` is newer than ``version`` (SC-UP-6)."""
    return is_newer(info.get('min_blender'), version)


def scene_warnings(info: dict, missing_count: int, project_version: Optional[str] = None,
                   notes: ReadNotes = ReadNotes()) -> List[str]:
    """The SC-RD-8 warnings for the SC-RD-6 ``info``; ``project_version`` may be unknown."""
    warnings = []
    saved_with = info.get('saved_with')
    if is_newer(saved_with, project_version) and not needs_newer_blender(info, project_version):
        warnings.append(f"Saved with Blender {saved_with}; this project renders with Blender {project_version}.")
    if info.get('engine_choice') is None:
        warnings.append(f"The scene uses render engine '{info.get('engine') or ''}', "
                        "which Sethlans does not render.")
    frame = info.get('frame_current')
    if isinstance(frame, int) and frame < 0:
        warnings.append(f"The scene's current frame is {frame}; Blender frames below 0 are not supported.")
    if notes.no_camera:
        warnings.append("The scene has no camera; Blender will not render it.")
    if missing_count > 0:
        warnings.append(f"{missing_count} external files are not in the upload; they will render as missing.")
    if notes.unchecked_files > 0:
        warnings.append(f"{notes.unchecked_files} external files could not be checked; "
                        "the scene is too large to check in full.")
    if notes.partial:
        warnings.append("Some scene settings could not be read; the scene is too large to read in full.")
    return warnings[:MAX_WARNINGS]
