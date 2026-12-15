# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker test isolation for the Blender benchmark (BM-10).  Not a test module.

Imported (as autouse fixtures) by the worker unit and integration conftests.

* The benchmark state (the answer's rows and epoch, the reported and has-run sets, the parked list) is
  process-wide and starts empty in every test.
* A device takes no Blender job until its benchmark has passed, so a test about something else, which
  builds a ``WorkerCapacity`` and reserves a slot, would get none. ``open_benchmark_gate`` clears every
  device of the profile. A test of the gate defines a fixture of the same name that does nothing (in its own
  ``conftest.py``), which replaces this one there.
"""
import pytest


@pytest.fixture(autouse=True)
def fresh_benchmark_state():
    from sethlans_worker_agent.benchmark import devices, due, pump, runner
    due.reset_for_tests()
    devices.reset_for_tests()
    pump.reset_for_tests()
    runner._set_running(False)
    yield
    due.reset_for_tests()
    devices.reset_for_tests()
    pump.reset_for_tests()
    runner._set_running(False)


@pytest.fixture(autouse=True)
def open_benchmark_gate(monkeypatch):
    from sethlans_worker_agent.capacity import bench_gate
    monkeypatch.setattr(bench_gate, 'cleared_locked',
                        lambda capacity: frozenset(capacity._profile.card_keys) | {'cpu'})
