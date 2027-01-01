# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""What every kind of picture shares: the refusal, and how much may stand beside the picture itself."""

# Colour profiles, embedded previews, notes and the like.  The largest colour profile a JPEG can hold is just under
# 16 MiB (255 segments of 64 KiB); this leaves as much again for the rest.
METADATA_BYTES = 32 * 1024 ** 2


class Refused(ValueError):
    """The picture asks for too much work; the text says why, in plain words."""
