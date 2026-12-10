# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UP-BLD-1: the source digest changes with the C++ and the descriptor's real content, and with nothing else."""
import json
import re

import pytest

from shared.unreal_plugin_digest import source_digest
from tests.unit.unreal_plugin._build_fakes import copy_plugin

CPP = "Source/SethlansUnreal/Private/SethlansUnrealBuildInfo.cpp"


@pytest.fixture
def plugin(tmp_path):
    return copy_plugin(tmp_path / "SethlansUnreal")


def _edit_uplugin(plugin, **changes):
    path = plugin / "SethlansUnreal.uplugin"
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(changes)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_digest_is_64_hex_and_repeatable(plugin):
    assert re.fullmatch(r"[0-9a-f]{64}", source_digest(plugin)) and source_digest(plugin) == source_digest(plugin)


def test_digest_ignores_python_the_stamp_file_and_volatile_descriptor_keys(plugin):
    """UP-BLD-1: Python, the stamp file and Version/VersionName/EngineVersion/Installed never change it."""
    before = source_digest(plugin)
    (plugin / "Content/Python/sethlans_unreal/_version.py").write_text("VERSION = '9.9.9'\n", encoding="utf-8")
    (plugin / "Source/SethlansUnreal/Private/SethlansBuildStamp.inl").write_text("changed\n", encoding="utf-8")
    _edit_uplugin(plugin, Version=77, VersionName="1.2.3", EngineVersion="5.9.0", Installed=True)
    assert source_digest(plugin) == before


def test_digest_changes_with_any_other_source_byte(plugin):
    before = source_digest(plugin)
    path = plugin / CPP
    path.write_bytes(path.read_bytes() + b" ")
    assert source_digest(plugin) != before


def test_digest_changes_with_a_new_source_file_and_a_descriptor_change(plugin):
    before = source_digest(plugin)
    _edit_uplugin(plugin, EnabledByDefault=False)
    changed = source_digest(plugin)
    (plugin / "Source/SethlansUnreal/Public/Extra.h").write_text("//\n", encoding="utf-8")
    assert len({before, changed, source_digest(plugin)}) == 3
