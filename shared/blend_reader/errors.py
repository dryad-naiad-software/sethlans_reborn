# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The one error the scene reader raises (Blender scenes SC-RD-4, SC-RD-5).

``str(exc)`` is a short, user-facing reason; the child prints it as the
reply's ``error`` (SC-RD-10).
"""


class BlendReadError(Exception):
    """The ``.blend`` cannot be read: unsupported, damaged, or over a limit."""
