# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The pristine-entry cache shared by the Unreal project-archive pipeline
(Unreal foundation FR-PA) and the Blender scene cache (Blender scenes
SC-WK-10).

This package deliberately contains no imports. It is shared worker code:
core worker code reaches the Unreal parts only through ``unreal_bridge``
(FR-WX-1, Dom N-5), and ``scene_cache`` imports the renderer-neutral
modules directly. Those never import ``unreal_executor`` (``cache_root``
holds the cache-root pieces ``recovery`` needs). Windows-only modules are
imported inside functions.
"""
