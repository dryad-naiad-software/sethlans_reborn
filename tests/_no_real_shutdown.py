# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""No test may start the manager's stop in the test process itself (#887)."""

import pytest

from sethlans_manager import shutdown_request


@pytest.fixture(autouse=True)
def _no_real_shutdown(monkeypatch):
    """A request the shutdown view should have refused fails its test and stops nothing.

    ``test_web_shutdown_api`` puts its own stand-in here; a manager in its own process is not touched.
    """
    def ask(_stop):
        raise AssertionError('A test reached the real shutdown of the manager')
    monkeypatch.setattr(shutdown_request, 'ask', ask)
