# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Limits of a Blender scene zip (Blender scenes SC-ZIP-2, SC-RD-3).

``SCENE_MAX_UNCOMPRESSED`` caps the declared uncompressed bytes of a scene
zip, and the decompressed bytes of a ``.blend`` the scene reader reads.
"""

GIB = 1024 ** 3
SCENE_MAX_UNCOMPRESSED = 64 * GIB
