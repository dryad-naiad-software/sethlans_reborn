# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fixtures for the Unreal-foundation worker unit tests."""
import pytest

from sethlans_worker_agent import share_files, share_folder
from sethlans_worker_agent.unreal_executor import image_names, job_dir, refused_projects, reserve_local, zen_start

from tests._unreal_system import windows_unreal_rules  # noqa: F401 (autouse, #749)

from ..executors._fakes import install_fake_unreal, reset_executor_state


@pytest.fixture(autouse=True)
def _reset_executor_state():
    reset_executor_state()
    job_dir.reset_for_tests()
    yield
    reset_executor_state()
    job_dir.reset_for_tests()


@pytest.fixture(autouse=True)
def _plenty_of_ram(monkeypatch):
    """The RAM gate's real readers (host RAM; Windows-only commit headroom) give room for any job.

    Tests of the gate itself pass their own ``ReserveDeps.ram_readers`` (render per card FR-PC-RAM-6).
    """
    monkeypatch.setattr(reserve_local, 'available_mb', lambda: 1 << 20)
    monkeypatch.setattr(reserve_local, 'commit_headroom_mb', lambda: 1 << 20)


@pytest.fixture(autouse=True)
def _windows_processes(monkeypatch):
    """Most fakes here are Windows programs; a test of the Linux rules sets its own (UL-PROC-2, UL-ZEN-2)."""
    monkeypatch.setattr(image_names, 'current', lambda: image_names.WINDOWS)
    monkeypatch.setattr(zen_start, 'server_table', lambda: None)
    zen_start.reset_for_tests()
    yield
    zen_start.reset_for_tests()


@pytest.fixture()
def fake_unreal(monkeypatch):
    return install_fake_unreal(monkeypatch)


@pytest.fixture(autouse=True)
def _unc_paths_open_as_they_are(monkeypatch):
    """The share is reached by its UNC text on every system, as on Windows; nothing refused is left over.

    Tests of the local share folder switch it off and give their own mount table, so none reads this machine's mounts.
    """
    monkeypatch.setattr(share_folder, 'native_unc', lambda: True)
    refused_projects.reset_for_tests()
    share_files.reset_for_tests()
    yield
    refused_projects.reset_for_tests()
    share_files.reset_for_tests()
