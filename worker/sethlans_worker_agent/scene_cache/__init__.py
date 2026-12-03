# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker's Blender scene cache (Blender scenes SC-WK).

The Unreal archive cache (``project_archive``) is the one cache for both
renderers: a scene is downloaded once from the manager and checked against
its SHA-256, a zip is unpacked with the safe extractor, the cached files
are read-only, each job renders from its own hard-linked work copy, the
scene is checked before and after every job, and idle scenes are evicted by
size, free disk and age.

* ``acquire(asset, job_id, abort)``: the job's scope (``acquire.py``);
* ``startup()``, ``blender_jobs_allowed()``, ``evict_old()``: the
  process's cache (``runtime.py``);
* ``SceneError``: a scene failure whose text is the job's error message.

SC-WK-10: this package never imports ``unreal_executor``, ``unreal_share``,
``share_copy``, ``reachability``, ``overlay`` or ``workspace``.
"""
from sethlans_worker_agent.scene_cache.acquire import SceneHandle, acquire
from sethlans_worker_agent.scene_cache.errors import SceneCacheUnavailable, SceneEntryBusy, SceneError
from sethlans_worker_agent.scene_cache.runtime import blender_jobs_allowed, evict_old, startup

__all__ = ['SceneCacheUnavailable', 'SceneEntryBusy', 'SceneError', 'SceneHandle', 'acquire',
           'blender_jobs_allowed', 'evict_old', 'startup']
