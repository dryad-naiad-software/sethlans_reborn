# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The add-on's core: plain Python, standard library only (BA-AD-3, BA-AD-5).

No module here imports ``bpy``, and every file parses as Python 3.11
(Blender 4.2's Python).  Modules import each other only with relative
imports inside this package, so ``core`` also loads on its own, outside
Blender, for the unit tests.
"""
