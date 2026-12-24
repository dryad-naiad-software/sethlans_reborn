# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Fixtures for the launcher integration tests.

``loop_run`` is the launcher loop in this process with its real children
(``_loop_harness.LoopRun``); it is stopped, and every child it started
ended, at teardown. It needs the pinned Caddy binary and skips without it.
``data_root`` and ``manager_process`` are the setup-mode tests' fixtures.
``world`` builds the fake outside world of a loop run (``_crash_world.World``).
"""
import pytest

from launcher import supervision
from tests.integration.manager.setup_mode.caddy_front import caddy_binary_or_skip
from tests.integration.manager.setup_mode.conftest import data_root, manager_process  # noqa: F401 - shared fixtures

from ._crash_world import World
from ._loop_harness import LoopRun


@pytest.fixture(autouse=True)
def _no_session_end_window(mocker):
    """#690: the real window and shutdown level only in a child process (``test_session_end``)."""
    return mocker.patch("launcher.session_end.start")


@pytest.fixture
def loop_run(tmp_path, monkeypatch):
    caddy_binary_or_skip()
    run = LoopRun(tmp_path, monkeypatch)
    yield run
    run.stop()


@pytest.fixture
def _clean_quit_state():
    supervision._reset_quit_requested_for_tests()
    yield
    supervision._reset_quit_requested_for_tests()
    supervision.take_caddy_supervisor()


@pytest.fixture
def world(mocker, tmp_path, _clean_quit_state):
    return lambda mode: World(mocker, tmp_path, mode)
