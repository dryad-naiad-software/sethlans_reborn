# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Errors of the Blender scene cache (Blender scenes SC-WK-5).

``SceneError``'s ``str()`` is the job's ERROR message, one of:

* "Scene download failed: <reason>"
* "Scene check failed: its SHA-256 differs from the manager's"
* "Unsafe scene zip: <reason> (<entry>)"
* "Not enough disk space for the scene: it needs <size>; the disk has <size> free
  and this worker keeps <n> GiB free ([scenes] MIN_FREE_GB)." (#441; with
  "(<size> of it set aside for other jobs)" after the free space when other
  jobs hold reservations)
* "Not enough room in the scene cache for the scene: it needs <size>; the cache
  may hold <n> GiB ([scenes] CACHE_MAX_GB) and what is already cached takes <size>."
* "Scene cache unavailable: <reason>"
* "Scene path too long for Blender on Windows (<n> characters, limit 259): <relative path>"
* "Invalid scene data from the manager."
* "The chosen .blend is not in the scene zip."

Every ``<reason>`` is a fixed text or a class name, never a local path
(SC-WK-5); the full text is logged on the worker at WARNING.

``SceneEntryBusy`` is not an ERROR: the scene's cache key is still being
disposed, or held by a job in a state a publish cannot replace (Blender
scenes C23-4), so the job is handed back (``scene_changed``).

``SceneDownloadError`` is raised on the copy thread for a failed download;
its text is the ``<reason>`` part.
"""

INVALID_PAYLOAD = "Invalid scene data from the manager."
BLEND_MISSING = "The chosen .blend is not in the scene zip."
PIN_MISMATCH = "Scene check failed: its SHA-256 differs from the manager's"


class SceneError(Exception):
    """A scene could not be made ready for the job; ``str(exc)`` is the job's error message."""


class SceneCacheUnavailable(SceneError):
    """The scene cache is not usable (not prepared, locked by another process, recovery failed)."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(f"Scene cache unavailable: {reason}")


class SceneEntryBusy(SceneError):
    """The scene's cache entry cannot be published now; the executor hands the job back (C23-4)."""

    def __init__(self):
        super().__init__("The cached scene is being replaced; the job is handed back.")


class SceneDownloadError(Exception):
    """The download from the manager failed; the message is the reason."""
