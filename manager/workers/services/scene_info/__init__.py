# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The manager side of the scene reader (Blender scenes SC-RD-1, SC-RD-2,
SC-RD-10, SC-UP-4, SC-UP-5).

``runner`` starts the sandboxed child and checks its reply (``reply``);
``child_process`` is its operating-system side; ``upload`` checks an upload
and builds a new asset's scene columns; ``actions`` holds choose-blend and
read-scene.
"""
