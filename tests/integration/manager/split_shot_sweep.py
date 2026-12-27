# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fixture that takes the pause between two sweeps of split shots away (#751).  Not a test module."""

import pytest

from workers.services import shot_system_sweep


@pytest.fixture(autouse=True)
def _split_shot_sweep_every_time(monkeypatch):
    """The sweep of split shots runs at every heartbeat of a test, whatever ran before it (#751)."""
    monkeypatch.setattr(shot_system_sweep, 'SWEEP_INTERVAL_S', 0)
    monkeypatch.setattr(shot_system_sweep, '_last_run', {})
