# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The add-on's Blender side (BA-AD-1): properties, panel, operators, the timer,
the scene facts and the packing child's script.

The modules that use ``bpy`` import it themselves; this file does not, so the
Blender-free modules here (``state``, ``cache_walk``, ``scene_files``) load
outside Blender for the unit tests.

``ADDON_PACKAGE`` is the add-on's top-level package (``bl_ext.<repo>.sethlans``
when installed): ``bpy.utils.extension_path_user`` and the preferences'
``bl_idname`` need it, never this subpackage's name (BA-AD-3).
"""

ADDON_PACKAGE = __package__.rpartition(".")[0]
