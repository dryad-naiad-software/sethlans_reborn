# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Autouse isolation for worker unit tests that run the main loop (imported by ``conftest.py``)."""
import types

import pytest


@pytest.fixture(autouse=True)
def no_unreported_blender_installs(monkeypatch):
    """#400, #776: no heartbeat answered and no version ready yet; ``report_new_installs`` sees no installed Blender.

    Every ``_run_loop_iteration`` runs ``system_monitor.report_new_installs``; after a real answered
    heartbeat it would scan this machine's per-user tools folder and send a second heartbeat. Only
    ``system_monitor``'s own reference is replaced (the poll and the heartbeat payload keep theirs);
    a test that needs installs patches ``system_monitor.tool_manager_instance`` itself.
    """
    from sethlans_worker_agent import system_monitor
    monkeypatch.setattr(system_monitor, '_answered_blenders', frozenset())
    monkeypatch.setattr(system_monitor, '_versions_ready', False)
    monkeypatch.setattr(system_monitor, '_last_heartbeat_answered', False)
    monkeypatch.setattr(system_monitor, 'tool_manager_instance', types.SimpleNamespace(scan_for_local_blenders=list))


@pytest.fixture(autouse=True)
def no_drain_for_an_install():
    """#777: no version holds claims back, and none was drained for before."""
    from sethlans_worker_agent import version_drain
    version_drain.reset_for_tests()
    yield
    version_drain.reset_for_tests()


@pytest.fixture(autouse=True)
def quiet_hold_and_manager_state(monkeypatch):
    """WM-PA-2, WM-PA-4: nothing holds the worker (no real idle or schedule check) and the manager's view is unknown.

    ``hold.verdict`` would run the real idle check on every ``_run_loop_iteration``; the hold tests
    patch it themselves or call it with their own fakes.
    """
    from sethlans_worker_agent import hold, manager_state
    from sethlans_worker_agent.identity import heartbeat as identity_heartbeat
    monkeypatch.setattr(hold, 'verdict', lambda: None)
    manager_state.reset_for_tests()
    identity_heartbeat._last_result = None
    yield
    manager_state.reset_for_tests()
    identity_heartbeat._last_result = None


@pytest.fixture(autouse=True)
def reset_poll_wake():
    """RP-1 to RP-8: the wake event, the pass floor, the burst counter and the heartbeat clock start fresh."""
    from sethlans_worker_agent import poll_wake
    poll_wake.reset_for_tests()
    yield
    poll_wake.reset_for_tests()


@pytest.fixture(autouse=True)
def _reset_api_auth_state():
    """Reset the api_auth module's threading.Event between tests."""
    from sethlans_worker_agent import api_auth
    api_auth._auth_failed.clear()
    api_auth._refused_token = None
    yield
    api_auth._auth_failed.clear()
    api_auth._refused_token = None


@pytest.fixture(autouse=True)
def free_page_port(mocker):
    """#610: the worker's start binds no real port to see whether its page's is free."""
    mocker.patch('shared.port_wait.is_free_on_loopback', return_value=True)


@pytest.fixture(autouse=True)
def no_child_guard(monkeypatch):
    """#640: on a Mac, no test starts a real guard process; the guard's own tests turn it on."""
    from sethlans_worker_agent import child_guard
    monkeypatch.setattr(child_guard, 'PLATFORM', 'no-guard')
