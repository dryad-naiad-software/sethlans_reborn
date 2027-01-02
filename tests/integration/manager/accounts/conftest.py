# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
import logging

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


class Lines(logging.Handler):
    """Every log line as text, with its traceback."""

    def __init__(self):
        super().__init__(logging.DEBUG)
        self.text = []

    def emit(self, record):
        self.text.append(self.format(record))


@pytest.fixture
def every_line(monkeypatch):
    """What all loggers write at DEBUG."""
    lines = Lines()
    for name in ('', 'workers', 'sethlans_manager', 'django', 'django.request'):
        logger = logging.getLogger(name)
        monkeypatch.setattr(logger, 'handlers', [lines])
        monkeypatch.setattr(logger, 'level', logging.DEBUG)
    logging.Logger.manager._clear_cache()
    yield lines.text
    logging.Logger.manager._clear_cache()
