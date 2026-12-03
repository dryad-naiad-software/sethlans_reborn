# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Errors of the shared zip rules (Blender scenes SC-ZIP-1; Unreal foundation
FR-PA-6/7).

``ArchiveError`` is a content or local failure whose ``str(exc)`` is the
message shown to the user. ``UnsafeArchiveError`` reports an archive (or
one entry) that breaks a zip rule; ``subject`` names the kind of archive
in that message. The worker's ``project_archive.errors`` re-exports both.
"""

UNREAL_SUBJECT = 'Unreal project archive'
SCENE_SUBJECT = 'Blender scene zip'


class ArchiveError(Exception):
    """A content or local failure; ``str(exc)`` is the job's error message."""


class UnsafeArchiveError(ArchiveError):
    """The archive (or one entry) breaks an extraction rule (FR-PA-6/7, SC-ZIP-2)."""

    def __init__(self, reason: str, entry: str = '', subject: str = UNREAL_SUBJECT):
        self.reason = reason
        self.entry = entry
        self.subject = subject
        text = f"Unsafe {subject}: {reason}"
        if entry:
            text += f" (entry {entry[:200]!r})"
        super().__init__(text)
