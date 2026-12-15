# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The benchmark tests see the real gate: the worker conftest's open gate does nothing here."""
import pytest


@pytest.fixture(autouse=True)
def open_benchmark_gate():
    yield
