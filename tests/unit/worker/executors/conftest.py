# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fixtures for the executor-interface unit tests."""
import pytest

from ._fakes import install_fake_unreal, reset_executor_state


@pytest.fixture(autouse=True)
def _reset_executor_state():
    reset_executor_state()
    yield
    reset_executor_state()


@pytest.fixture()
def fake_unreal(monkeypatch):
    return install_fake_unreal(monkeypatch)
