# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The plain values the main thread hands to the core (BA-AD-5, BA-PF-1).

- ``SceneFacts``: what ``glue/scene_facts.py`` reads from ``bpy`` on the main
  thread (file state, scene settings, file lists).
- ``SendPlan``: the panel's choices and the paths of a send, built on the
  main thread at Check or Send.
- ``FileItem``: one file of a finding (``path``, ``kind``, ``reason``).
- ``Finding``: one pre-flight result (``level``, ``code``, ``text``, up to
  200 ``items`` and the count beyond in ``more``).

Everything is immutable (frozen dataclasses, tuples), so the task thread
can read it while the main thread goes on; nothing here touches ``bpy``.
"""

import dataclasses

from .errors import clean_text

ERROR = 'error'
WARNING = 'warning'
MAX_ITEMS = 200
PATH_CHARS = 1024
KIND_CHARS = 32

PROJECT_NEW = 'NEW'
PROJECT_EXISTING = 'EXISTING'
RENDER_STILL = 'STILL'
RENDER_ANIMATION = 'ANIMATION'


@dataclasses.dataclass(frozen=True)
class FileItem:
    """A file named by a finding."""

    path: str
    kind: str
    reason: str = ''


@dataclasses.dataclass(frozen=True)
class Finding:
    """One pre-flight result; ``items`` holds at most 200 files, ``more`` counts the rest."""

    level: str
    code: str
    text: str
    items: tuple = ()
    more: int = 0


def _clean_item(item):
    return FileItem(clean_text(item.path, PATH_CHARS), clean_text(item.kind, KIND_CHARS), clean_text(item.reason))


def finding(level, code, text, items=()):
    """A ``Finding`` with its text and items cleaned by the text rule and its items cut to ``MAX_ITEMS``.

    Texts and paths can come from the manager or the packing child, so
    control and bidi characters are removed before they are shown.
    """
    items = tuple(items)
    kept = tuple(_clean_item(item) for item in items[:MAX_ITEMS])
    return Finding(level, code, clean_text(text), kept, max(0, len(items) - MAX_ITEMS))


@dataclasses.dataclass(frozen=True)
class SceneFacts:
    """What the main thread read from ``bpy`` (BA-PF-1, BA-PF-4).

    File lists hold ``FileItem`` values with absolute paths:
    ``missing_files`` (PF-W1), ``unpackable`` (PF-W2, the main-thread list of
    BA-PF-4) and ``packable_files`` (the external files packing will put into
    the copy, for PF-W8).
    """

    online_access: bool = False
    is_saved: bool = False
    is_dirty: bool = False
    filepath: str = ''
    scene_name: str = ''
    engine: str = ''
    frame_current: int = 1
    frame_start: int = 1
    frame_end: int = 250
    frame_step: int = 1
    has_camera: bool = True
    file_format: str = 'PNG'
    jpeg_quality: int = 90
    color_depth: str = '8'
    cycles_device: str = ''
    uses_osl: bool = False
    use_denoising: bool = False
    denoiser: str = ''
    has_file_output_node: bool = False
    blender_version: tuple = (0, 0, 0)
    missing_files: tuple = ()
    unpackable: tuple = ()
    packable_files: tuple = ()


@dataclasses.dataclass(frozen=True)
class SendPlan:
    """The panel's choices and the paths of one send, read on the main thread.

    ``project_series`` is the existing project's Blender ``(major, minor)``
    (``None`` when unknown or for a new project).  ``frame_start`` and
    ``frame_end`` are the same frame for a still.  ``manager_addon_version``
    is the version the manager offers (from ``client-tokens/me/`` or the
    redeem answer), ``None`` when not known.
    """

    project_mode: str = PROJECT_NEW
    project_name: str = ''
    project_id: str | None = None
    project_series: tuple | None = None
    job_name: str = ''
    render_mode: str = RENDER_STILL
    frame_start: int = 1
    frame_end: int = 1
    frame_step: int = 1
    render_device: str = 'ANY'
    output_format: str = 'PNG'
    scene_name: str = ''
    blend_path: str = ''
    binary_path: str = ''
    pack_script: str = ''
    store_folder: str = ''
    addon_version: str = ''
    manager_addon_version: str | None = None
