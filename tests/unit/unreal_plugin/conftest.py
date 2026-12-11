# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
import pytest

from tests.unit.unreal_plugin._plugin_zip_fakes import install


@pytest.fixture
def world(monkeypatch, tmp_path):
    """A plugin source copy, pins and a cache folder under ``tmp_path``, nothing fetched yet."""
    return install(monkeypatch, tmp_path)
