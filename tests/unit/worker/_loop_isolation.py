# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Autouse isolation for worker unit tests that run the main loop (imported by ``conftest.py``)."""
import types

import pytest


@pytest.fixture(autouse=True)
def no_unreported_blender_installs(monkeypatch):
    """#400: no heartbeat answered yet, and ``report_new_installs`` sees no installed Blender.

    Every ``_run_loop_iteration`` runs ``system_monitor.report_new_installs``; after a real answered
    heartbeat it would scan this machine's per-user tools folder and send a second heartbeat. Only
    ``system_monitor``'s own reference is replaced (the poll and the heartbeat payload keep theirs);
    a test that needs installs patches ``system_monitor.tool_manager_instance`` itself.
    """
    from sethlans_worker_agent import system_monitor
    monkeypatch.setattr(system_monitor, '_answered_blenders', frozenset())
    monkeypatch.setattr(system_monitor, '_last_heartbeat_answered', False)
    monkeypatch.setattr(system_monitor, 'tool_manager_instance', types.SimpleNamespace(scan_for_local_blenders=list))
