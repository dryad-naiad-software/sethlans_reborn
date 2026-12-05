# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sethlans add-on for Blender: send the open scene to a Sethlans render farm.

Blender reads the add-on's name, version and permissions from
``blender_manifest.toml``; there is no ``bl_info``.

This module imports nothing from Blender at module level: ``bpy`` and the
Blender-facing modules (``glue``) are imported inside ``register()`` and
``unregister()``, so the Blender-free modules of this package can be
imported and tested outside Blender.
"""


def register():
    """Called by Blender when the add-on is enabled (BA-AD-4)."""
    from .glue import registration
    registration.register()


def unregister():
    """Called by Blender when the add-on is disabled (BA-AD-4)."""
    from .glue import registration
    registration.unregister()
