# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker test isolation for the shared cache state (Unreal review UC3-5; concurrency review C23-5).

Imported (as an autouse fixture) by the worker unit and integration conftests.

* ``volume_ledger``'s registry is process-wide and keyed by ``st_dev``; every ``tmp_path`` shares one
  volume, so a reservation or a registered cache left by one test would reach the next one.
* The scene cache's poll gate is closed until ``startup()`` (C23-5). Worker tests run as after a
  successful start (``open_for_tests``); the scene cache tests reset it to closed themselves.
"""
import pytest


@pytest.fixture(autouse=True)
def fresh_volume_ledgers_and_open_scene_gate():
    from sethlans_worker_agent.project_archive import volume_ledger
    from sethlans_worker_agent.scene_cache import runtime
    volume_ledger.reset_for_tests()
    runtime.reset_for_tests()
    runtime.open_for_tests()
    yield
    runtime.reset_for_tests()
    volume_ledger.reset_for_tests()
