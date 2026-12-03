# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene runner's real order with the real operating system (security
review M1, C23-6): Job first, the child started suspended, put in the Job,
resumed, then given its request. The child refuses to read (exit 2) when
it is not in a Job with the memory limit, so a ``ready`` read proves the
order holds, from source in a venv too (where ``python.exe`` is a launcher
that starts the real interpreter as its child).
"""
import json
import threading

from workers.services.scene_info import runner

from .scene_helpers import SCENES


def test_a_real_read_through_the_default_hooks_is_limited_and_ready():
    """M1, C23-6, M6: the default hooks read a real ``.blend`` (inside the Job on Windows, minimal env)."""
    result = runner.read_scene(SCENES / 's45.blend', 'blend', hooks=runner.Hooks(),
                               slots=threading.BoundedSemaphore(2))
    assert result.ok, result.error
    expected = json.loads((SCENES / 's45.json').read_text(encoding='utf-8'))['s45.blend']
    assert {key: result.info[key] for key in expected} == expected
