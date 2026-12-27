# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Which system's Unreal rules a test runs under (#749).

The worker takes them from ``system_table`` by the running system. A test
about Windows command lines, folders or texts must see the Windows record on
the Linux and macOS runners too, and the Linux tests must run on Windows.
"""
import pytest

from sethlans_worker_agent.unreal_executor import system_table

WINDOWS, LINUX, MACOS = 'win32', 'linux', 'darwin'


def pin_system(monkeypatch, platform: str) -> None:
    """The worker's Unreal rules are those of ``sys.platform == platform``."""
    monkeypatch.setattr(system_table, '_platform', lambda: platform)


@pytest.fixture(autouse=True)
def windows_unreal_rules(monkeypatch):
    """Import it into a conftest whose tests are about Windows renders; ``pin_system`` in a test wins."""
    pin_system(monkeypatch, WINDOWS)
