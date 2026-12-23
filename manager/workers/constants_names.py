# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Lengths of job names (#643)."""

# What a person or client may type for a job, a tiled job or an animation.
JOB_NAME_TYPED_LENGTH = 40

# The ``Job.name`` column, which also holds the names the manager builds for child jobs. The longest is a
# tiled animation's: 40 (the animation) + 7 ("_Frame_") + 7 (a Blender frame, at most 1048574) + 9 ("_Tile_4_4")
# = 63. A tiled job's needs less: 40 + 13 ("_Tile_y_x" with at most 100,000 tiles). Animations are Blender only.
JOB_NAME_COLUMN_LENGTH = 100
