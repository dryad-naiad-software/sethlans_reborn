# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Forget the Blender cache's remembered platform times around every manager test (#326).  Not a test module.

``wanted._last_reported`` is process-wide; the manager conftests import this autouse fixture so no test leaks it.
"""

import pytest


@pytest.fixture(autouse=True)
def _forget_reported_platforms():
    from workers.services.blender_cache import wanted
    wanted.reset_for_tests()
    yield
    wanted.reset_for_tests()
