# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
import pytest

from tests.integration.manager.scene_helpers import scene_roots  # noqa: F401  (fixture of ``world``)
from workers.services import login_limits, signup_limits

from .scope_helpers import unreal_scene, world  # noqa: F401  (fixtures)


@pytest.fixture(autouse=True)
def fresh_login_limits():
    """Every test starts with empty sign-in and password limits."""
    login_limits.reset()
    signup_limits.reset()
    yield
    login_limits.reset()
    signup_limits.reset()
