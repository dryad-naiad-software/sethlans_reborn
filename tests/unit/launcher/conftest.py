# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared launcher unit-test fixtures.

Issue #163 introduces a process-wide :class:`threading.Event` in
:mod:`launcher.supervision` (``_quit_requested``). It is consulted by
every launcher wait loop and by the cold-boot health probe. Without test isolation, a test that sets the event would
poison every subsequent test in the same process — they would observe
``quit_requested`` instantly and skip their happy paths.

Issue #185 expanded this to clear ``_shutdown_event`` as well: tests
in ``test_tray_quit_event.py`` set the shutdown event in their
``finally`` blocks but never clear it, so a follow-up test that
spawns a fresh IPC poll thread would see the loop's
``while not _shutdown_event.is_set()`` guard exit on the first
iteration. On macOS CI this manifested as a flaky 2-second wait that
never observed the quit marker; clearing the event before each test
removes the cross-test leak entirely.

The autouse fixture below clears both events before AND after each
test, so cross-test contamination is impossible regardless of whether
the test under inspection sets either directly or via a code path
that sets one as a side effect.
"""

from __future__ import annotations

import pytest

from launcher import children_record
from launcher import running_children as rc
from launcher import supervision, web_shutdown
from tests.unit.launcher._loop_fakes import FakeProc


@pytest.fixture(autouse=True)
def _reset_supervision_state():
    """Clear ``_quit_requested`` and ``_shutdown_event`` around each test.

    The before-clear protects this test from leaks left by prior
    tests (in case some other path forgets to clean up). The
    after-clear protects subsequent tests from this test.
    """
    supervision._reset_quit_requested_for_tests()
    web_shutdown.reset_for_tests()
    supervision.get_shutdown_event().clear()
    yield
    supervision._reset_quit_requested_for_tests()
    web_shutdown.reset_for_tests()
    supervision.get_shutdown_event().clear()


@pytest.fixture(autouse=True)
def _no_session_end_window(mocker):
    """#690: no test makes the real window or changes the shutdown level of the pytest process."""
    return mocker.patch("launcher.session_end.start")


@pytest.fixture(autouse=True)
def _free_manager_ports(mocker):
    """#610: no start looks at this machine's real ports."""
    return mocker.patch('shared.port_wait.is_free_on_loopback', return_value=True)


@pytest.fixture(autouse=True)
def _no_children_record():
    """#610: no test leaves its record of children bound for the next one."""
    children_record._record = None
    yield
    children_record._record = None


@pytest.fixture
def settings_dir(monkeypatch, tmp_path):
    """A per-test settings folder (``SETHLANS_SETTINGS_DIR``) holding ``sethlans.ini``.

    The folder is not created: the code under test creates it owner-only.
    """
    folder = tmp_path / "settings"
    monkeypatch.setenv("SETHLANS_SETTINGS_DIR", str(folder))
    monkeypatch.setenv("SETHLANS_SETTINGS_FILE", str(folder / "sethlans.ini"))
    return folder


@pytest.fixture(autouse=True)
def _no_custom_settings_at_launch(monkeypatch):
    """FR-AL-3: ``child_env``'s launch-time flag is False for every test; one that runs the real
    ``prepare_launcher_environment`` is put back afterwards."""
    from launcher import child_env
    monkeypatch.setattr(child_env, "_launched_with_custom", False)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def parts(mocker):
    m = mocker.MagicMock()
    m.clock = Clock()
    mocker.patch.object(rc.front_door, "step")  # the front door has its own tests
    m.probe = mocker.patch.object(rc.health_probe, "probe_health_once", return_value=False)
    m.state = mocker.patch.object(rc, "setup_state")
    m.start_manager = mocker.patch.object(rc.components, "start_manager", side_effect=lambda log: FakeProc(pid=11))
    m.start_worker = mocker.patch.object(rc.components, "start_worker", side_effect=lambda log: FakeProc(pid=22))
    m.stop_broadcaster = mocker.patch.object(rc.supervision, "stop_broadcaster")
    mocker.patch.object(rc.caddy_wiring, "loopback_ports", return_value=(1, 8090, 8088))
    m.listening = mocker.patch.object(rc.waitress_ready, "listener_is_ours", return_value=True)
    return m
