# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Open the manager's benchmark gate for manager tests (BM-18, RT-5).  Not a test module.

A Blender claim, and a retry's "another machine", need a current ``done`` benchmark row.  Most manager
tests are about something else and make workers with no rows, so the manager conftests import this
autouse fixture: every worker counts as having a passed device.  A test of the gate itself defines a
module-level fixture of the same name that does nothing, which replaces this one for that module.
"""

import pytest


@pytest.fixture(autouse=True)
def _open_benchmark_gate(monkeypatch):
    from workers.services import benchmark_gate

    def every_worker_cleared(workers, render_devices):
        pks = {worker.pk for worker in workers}
        return {render_device: set(pks) for render_device in render_devices}
    monkeypatch.setattr(benchmark_gate, 'cleared_by_render_device', every_worker_cleared)
