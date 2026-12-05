# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What a send needs from Blender, read on the main thread (BA-AD-5, BA-NET-6, BA-PK-1).

- ``user_folder()``: the add-on's user folder,
  ``bpy.utils.extension_path_user(ADDON_PACKAGE, create=True)``; ``None`` when
  Blender gives none (the add-on was not installed as an extension).
- ``build_plan(context)``: the panel's choices and the paths of a send as a
  ``SendPlan`` of plain values (Blender's binary, the saved file, the
  packing script, the user folder, the scene shown in the panel).
"""

import os

import bpy

from .._version import VERSION
from ..core.facts import PROJECT_EXISTING, RENDER_ANIMATION, SendPlan
from . import ADDON_PACKAGE
from .state import STATE

NOT_EXTENSION_TEXT = "Sethlans works only when installed as an extension (Install from Disk in Get Extensions)."
PACK_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pack_script.py")


def user_folder():
    """The add-on's user folder, or ``None`` when this is not an installed extension."""
    try:
        return bpy.utils.extension_path_user(ADDON_PACKAGE, create=True)
    except ValueError:  # "The package does not name an extension"
        return None


def connection():
    """The stored connection (``None`` when not connected; ``STATE.store_problem`` says why)."""
    return STATE.connection(user_folder())


def blender_version_text():
    return '.'.join(str(part) for part in bpy.app.version)


def _project(props):
    """``(mode, name, id, series)``; for an existing project, the chosen one's name and series."""
    if props.project_mode != PROJECT_EXISTING:
        return props.project_mode, props.project_name, None, None
    chosen = STATE.chosen_project()
    if chosen is None:
        return PROJECT_EXISTING, '', None, None
    return PROJECT_EXISTING, chosen['name'], chosen['id'], chosen['series']


def build_plan(context):
    """The ``SendPlan`` of the panel's fields and ``context.scene``."""
    props = context.window_manager.sethlans
    mode, name, project_id, series = _project(props)
    animation = props.render_mode == RENDER_ANIMATION
    start, end = (props.frame_start, props.frame_end) if animation else (props.frame, props.frame)
    return SendPlan(
        project_mode=mode,
        project_name=name,
        project_id=project_id,
        project_series=series,
        job_name=props.job_name,
        render_mode=props.render_mode,
        frame_start=start,
        frame_end=end,
        frame_step=props.frame_step if animation else 1,
        render_device=props.device,
        output_format=props.output_format,
        scene_name=context.scene.name,
        blend_path=bpy.data.filepath,
        binary_path=bpy.app.binary_path,
        pack_script=PACK_SCRIPT,
        store_folder=user_folder() or '',
        addon_version=VERSION,
        manager_addon_version=STATE.manager_addon_version,
    )
