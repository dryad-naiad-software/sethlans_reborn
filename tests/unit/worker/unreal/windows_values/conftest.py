# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fixtures for the Windows-values tests (#755)."""
import pytest

from ._projects import World


@pytest.fixture()
def world(tmp_path):
    return World(tmp_path)
