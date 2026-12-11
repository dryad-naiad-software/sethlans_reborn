# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
import pytest

from tests._client_home import client_home  # noqa: F401 - the editor clients' scratch profile
from tests._unreal_plugin_tree import plugin_package


@pytest.fixture
def plugin(tmp_path):
    """The plugin's ``sethlans_unreal`` imported from a copy of ``Content/Python/`` and the shared modules in
    ``tmp_path`` (as the assembly lays it out); removed from ``sys.modules`` and ``sys.path`` afterwards."""
    with plugin_package(tmp_path) as package:
        yield package
