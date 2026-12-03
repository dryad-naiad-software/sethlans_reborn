# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scene cache test isolation: no published scene cache, volume ledger or owner lock outlives a test."""
import pytest

from sethlans_worker_agent.project_archive import owner_lock, volume_ledger
from sethlans_worker_agent.scene_cache import runtime


@pytest.fixture(autouse=True)
def _fresh_scene_cache_state():
    runtime.reset_for_tests()
    volume_ledger.reset_for_tests()
    yield
    runtime.reset_for_tests()
    volume_ledger.reset_for_tests()
    owner_lock.release_for_process()
