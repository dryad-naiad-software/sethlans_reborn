# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Keep the real free space of the test computer out of the alerts (#932).  Not a test module.

A tick of the worker watch also looks for a nearly full disk. On a computer with little free space that
would add an alert to tests that count them, so the manager conftests import this autouse fixture: the watch
knows no folder. The tests of the disk alert itself name their own folders.
"""

import pytest


@pytest.fixture(autouse=True)
def _no_disk_alert(monkeypatch):
    from workers.services import disk_alert

    monkeypatch.setattr(disk_alert, 'folders', dict)
    disk_alert.reset_for_tests()
    yield
    disk_alert.reset_for_tests()
