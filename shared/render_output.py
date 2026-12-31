# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Lines the worker puts into the stored output of a job, and what they tell the manager (#889)."""

# The first line of a text whose beginning was left out.
OMITTED_HEAD_MARKER = "[... earlier output omitted ...]\n"
# Between the normal output of a failed Blender run and its error output.
ERROR_OUTPUT_HEADING = "--- Blender's error output ---\n"


def was_cut(text: str) -> bool:
    """Whether the worker left out the beginning of the output, or of its error output."""
    return OMITTED_HEAD_MARKER in text
