# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A stand-in for the Blender scene scope (``scene_cache.acquire``) in executor tests.

``fake_scene(mocker, blend_path)`` makes every ``scene_cache.acquire(asset, job_id, abort)``
yield a handle whose ``blend_path`` is ``blend_path``; the returned ``FakeScene`` counts the
scopes entered and exited (SC-WK-4: one exit per job, whatever ended it). ``failing_scene``
makes ``acquire`` raise ``SceneError(message)`` before the scope is entered. ``changed=True``
marks the handle changed on exit, as the real scope does after a failed post-job stat walk.

Module name starts with an underscore so pytest does not collect it.
"""
import contextlib
import os
from types import SimpleNamespace

from sethlans_worker_agent.scene_cache import SceneError


class FakeScene:
    def __init__(self, blend_path, changed=False):
        self.blend_path = str(blend_path)
        self.changed = changed
        self.calls = []   # (asset, job_id, abort) per acquire
        self.exits = 0

    @contextlib.contextmanager
    def acquire(self, asset, job_id, abort):
        self.calls.append((asset, job_id, abort))
        handle = SimpleNamespace(blend_path=self.blend_path, work_root=os.path.dirname(self.blend_path), changed=False)
        try:
            yield handle
        finally:
            self.exits += 1
            handle.changed = self.changed


def fake_scene(mocker, blend_path, changed=False) -> FakeScene:
    """Patch ``scene_cache.acquire`` to yield ``blend_path``; returns the counting fake."""
    fake = FakeScene(blend_path, changed)
    mocker.patch('sethlans_worker_agent.scene_cache.acquire', side_effect=fake.acquire)
    return fake


def failing_scene(mocker, message='Scene download failed: HTTP 404'):
    """Patch ``scene_cache.acquire`` to raise ``SceneError(message)``; returns the mock."""
    return mocker.patch('sethlans_worker_agent.scene_cache.acquire', side_effect=SceneError(message))
