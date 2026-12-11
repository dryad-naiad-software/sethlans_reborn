# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
import pytest

from tests._unreal_plugin_tree import plugin_package
from tests.unit.unreal_plugin._plugin_zip_fakes import install
from tests.unit.unreal_plugin._preflight_world import World


@pytest.fixture
def world(monkeypatch, tmp_path):
    """A plugin source copy, pins and a cache folder under ``tmp_path``, nothing fetched yet."""
    return install(monkeypatch, tmp_path)


@pytest.fixture
def plugin(tmp_path):
    """The plugin's ``sethlans_unreal`` imported from a copy of ``Content/Python/`` and the shared modules in
    ``tmp_path`` (as the assembly lays it out); removed from ``sys.modules`` and ``sys.path`` afterwards."""
    with plugin_package(tmp_path) as package:
        yield package


@pytest.fixture
def farm(plugin, tmp_path):
    """One clean pre-flight world (editor facts, plan, connection, settings) to change one field of."""
    return World(plugin, tmp_path)
