# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Assembly of the Unreal plugin zip (UP-PKG-3, UP-PL-4, UP-CPP-1; chunk 3 unit test 7)."""
import io
import json
import os
import re
import zipfile

import pytest

from shared import blender_addon_build
from shared.unreal_plugin_build.assemble import SHARED_MODULES, build_plugin_zip
from shared.unreal_plugin_build.readiness import check
from shared.unreal_plugin_digest import stamp_text

VERSION = "1.2.3"
ALLOWED = re.compile(r"SethlansUnreal/(SethlansUnreal\.uplugin|LICENSE|Binaries/Win64/[^/]+|"
                     r"Source/.+\.(h|hpp|cpp|inl|cs)|Content/Python/.+\.py)")


def _zip(world, platform="Win64", version=VERSION):
    world.add(platform=platform)
    return build_plugin_zip("5.8", platform, version, check("5.8", platform))


def _members(data):
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return {name: zf.read(name) for name in zf.namelist()}


def test_two_assemblies_give_the_same_bytes_with_only_allowed_names(world):
    """UP-PKG-3: deterministic, and only the allowed kinds of file."""
    world.add()
    ready = check("5.8", "Win64")
    first = build_plugin_zip("5.8", "Win64", VERSION, ready)
    assert first == build_plugin_zip("5.8", "Win64", VERSION, ready)
    members = _members(first)
    assert members and all(ALLOWED.fullmatch(name) for name in members), sorted(members)
    assert not any("build-info" in name for name in members)
    assert len(first) < 32 * 1024 * 1024


def test_the_uplugin_gets_the_version_and_enabled_by_default(world):
    """UP-PKG-3, UP-CPP-1: ``Installed`` kept, ``EnabledByDefault`` written back, versions rewritten."""
    members = _members(_zip(world))
    text = members["SethlansUnreal/SethlansUnreal.uplugin"].decode()
    data = json.loads(text)
    assert data["Installed"] is True
    assert data["EnabledByDefault"] is True
    assert (data["VersionName"], data["Version"]) == (VERSION, 1002003)
    assert list(data)[:3] == ["FileVersion", "Version", "VersionName"]
    assert text.endswith("}\n") and "\t" in text


def test_the_python_files_and_stamp_carry_the_build_facts(world):
    """UP-PKG-3: ``_version.py``, ``_build.py`` and the stamp file are written."""
    members = _members(_zip(world))
    base = "SethlansUnreal/Content/Python/sethlans_unreal/"
    assert f'VERSION = "{VERSION}"' in members[base + "_version.py"].decode()
    build = members[base + "_build.py"].decode()
    assert f'SOURCE_DIGEST = "{world.digest}"' in build
    assert 'SUPPORTED_SERIES = ("5.8",)' in build
    stamp = "SethlansUnreal/Source/SethlansUnreal/Private/SethlansBuildStamp.inl"
    assert members[stamp].decode() == stamp_text(world.digest)
    assert members["SethlansUnreal/Binaries/Win64/a.dll"] == b"binary a"


def test_the_shared_modules_are_byte_equal_to_their_source(world):
    """UP-PL-4, #475: the seven modules copied from the Blender add-on."""
    members = _members(_zip(world))
    core = blender_addon_build.addon_source_dir() / "core"
    for name in SHARED_MODULES:
        copied = members[f"SethlansUnreal/Content/Python/sethlans_unreal/core/{name}"]
        assert copied == (core / name).read_bytes()


def test_a_second_platform_gets_its_own_binaries(world):
    """UP-PKG-3: only the platform's binaries ship."""
    members = _members(_zip(world, platform="Linux"))
    assert any(n.startswith("SethlansUnreal/Binaries/Linux/") for n in members)
    assert not any("Win64" in n for n in members)


def test_a_link_in_the_sources_raises(world):
    """UP-PKG-3: a link anywhere in the walked sources fails the build (as BA-AD-7)."""
    world.add()
    ready = check("5.8", "Win64")
    target = world.plugin / "Source" / "SethlansUnreal" / "Public" / "SethlansUnrealBuildInfo.h"
    try:
        os.symlink(target, world.plugin / "Source" / "link.h")
    except (OSError, NotImplementedError):
        pytest.skip("this OS refuses to make a link here")
    with pytest.raises(ValueError, match="Link"):
        build_plugin_zip("5.8", "Win64", VERSION, ready)


@pytest.mark.parametrize("version", ["1.2", "1.2.1000", "0.0.0+unknown"])
def test_a_bad_version_raises(world, version):
    """UP-PKG-3: a part of 1000 or more, or a non-semver version, is a ``ValueError``."""
    world.add()
    with pytest.raises(ValueError):
        build_plugin_zip("5.8", "Win64", version, check("5.8", "Win64"))


@pytest.mark.parametrize("kind", ["platform", "series", "not installed"])
def test_a_build_for_something_else_raises(world, kind):
    """UP-PKG-3: the build's platform, engine series and ``Installed`` are checked before assembly."""
    world.add(uplugin={"FileVersion": 3, "Installed": False} if kind == "not installed" else None)
    ready = check("5.8", "Win64")
    if kind != "not installed":
        ready.info["platform" if kind == "platform" else "engine_series"] = "Linux" if kind == "platform" else "5.9"
    with pytest.raises(ValueError):
        build_plugin_zip("5.8", "Win64", VERSION, ready)


def test_a_same_named_core_file_in_the_source_raises(world):
    """UP-PKG-3: the plugin source may not carry its own copy of a shared module."""
    world.add()
    ready = check("5.8", "Win64")
    core = world.plugin / "Content" / "Python" / "sethlans_unreal" / "core"
    core.mkdir(exist_ok=True)
    (core / "store.py").write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="store.py"):
        build_plugin_zip("5.8", "Win64", VERSION, ready)
