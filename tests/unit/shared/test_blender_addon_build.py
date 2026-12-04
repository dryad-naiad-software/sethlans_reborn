# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``shared.blender_addon_build`` on the real add-on source (BA-AD-2, BA-AD-7).

The real tree is only read: the import check turns off bytecode writing so no
``__pycache__`` lands in ``blender_addon/sethlans``. Broken sources are in
``test_blender_addon_build_source.py``.
"""

import importlib.util
import io
import os
import shutil
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

import shared.version
from shared import blender_addon_build as build
from shared.blender_addon_build import AddonSourceMissing, AddonVersionInvalid

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "blender_addon" / "sethlans"
MANIFEST_KEYS = {"schema_version", "id", "version", "name", "tagline", "maintainer", "type",
                 "blender_version_min", "license", "copyright", "permissions"}


@pytest.fixture
def real_version(monkeypatch):
    """``get_version()`` read afresh from the repo ``VERSION`` (no cached value from other tests)."""
    monkeypatch.setattr(shared.version, "_cached_version", None)
    return shared.version.get_version()


def _members(data):
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return {name: zf.read(name) for name in zf.namelist()}


def test_file_dates_do_not_change_the_bytes(real_version, tmp_path):
    """BA-AD-7 (test 6): two builds, the real source and a copy with other file dates, give the same bytes."""
    copy = tmp_path / "sethlans"
    shutil.copytree(ADDON, copy, ignore=shutil.ignore_patterns("__pycache__"))
    for path in copy.rglob("*"):
        os.utime(path, (1_000_000_000, 1_000_000_000))
    assert build.build_addon_zip(source_dir=copy) == build.build_addon_zip()


def test_manifest_and_module_carry_get_version(real_version):
    """BA-AD-7 (test 6): the manifest's ``version`` and ``_version.VERSION`` equal ``get_version()``."""
    members = _members(build.build_addon_zip())
    namespace = {}
    exec(compile(members["_version.py"].decode("utf-8"), "_version.py", "exec"), namespace)
    assert tomllib.loads(members["blender_manifest.toml"].decode("utf-8"))["version"] == real_version
    assert namespace["VERSION"] == real_version


def test_manifest_has_the_extension_keys(real_version):
    """BA-AD-2: the shipped manifest parses and has exactly the agreed keys and values."""
    manifest = tomllib.loads(_members(build.build_addon_zip())["blender_manifest.toml"].decode("utf-8"))
    assert set(manifest) == MANIFEST_KEYS
    assert (manifest["schema_version"], manifest["id"], manifest["type"]) == ("1.0.0", "sethlans", "add-on")
    assert manifest["blender_version_min"] == "4.2.0"
    assert manifest["license"] == ["SPDX:GPL-2.0-or-later"]
    assert set(manifest["permissions"]) == {"network", "files"}


def test_zip_holds_only_allowed_names_and_the_license(real_version):
    """BA-AD-7 (test 6): manifest, ``*.py`` and ``LICENSE`` only; no caches, tests or hidden names."""
    members = _members(build.build_addon_zip())
    assert {"LICENSE", "blender_manifest.toml", "__init__.py", "_version.py"} <= set(members)
    assert members["LICENSE"] == (ROOT / "LICENSE").read_bytes()
    for name in set(members) - {"LICENSE", "blender_manifest.toml"}:
        parts = name.split("/")
        assert name.endswith(".py"), name
        assert not any(p == "__pycache__" or p.startswith(".") or p in ("tests", "test") for p in parts), name
        assert not (parts[-1].startswith("test_") or parts[-1].endswith("_test.py")), name


def test_zip_is_under_one_mib(real_version):
    """BA-AD-7 (test 6): the zip stays small enough to hold in memory."""
    assert len(build.build_addon_zip()) < 1024 * 1024


@pytest.mark.parametrize("version", ["0.2.0", "10.20.30"])
def test_check_version_accepts_major_minor_patch(version):
    """BA-AD-7: plain ``MAJOR.MINOR.PATCH`` is accepted unchanged."""
    assert build.check_version(version) == version


@pytest.mark.parametrize("version", [
    "0.0.0+unknown", "1.2", "1.2.3.4", "v1.2.3", "1.2.3-rc1", " 1.2.3", "1.2.3\n", "１.2.3", "", None,
])
def test_check_version_refuses_anything_else(version):
    """BA-AD-7 (test 6): a version that is not plain ``MAJOR.MINOR.PATCH`` raises."""
    with pytest.raises(AddonVersionInvalid):
        build.check_version(version)


def test_unknown_get_version_refuses_the_build(monkeypatch):
    """BA-AD-7 (test 6): the ``0.0.0+unknown`` fallback of ``get_version()`` fails the build."""
    monkeypatch.setattr(build, "get_version", lambda: "0.0.0+unknown")
    with pytest.raises(AddonVersionInvalid):
        build.build_addon_zip()


def test_missing_source_wins_over_a_bad_version(tmp_path):
    """BA-AD-7: the source is checked first, so a missing add-on reports as missing."""
    with pytest.raises(AddonSourceMissing):
        build.build_addon_zip("0.0.0+unknown", source_dir=tmp_path / "absent")


@pytest.mark.parametrize("frozen", [False, True], ids=["source", "frozen"])
def test_source_and_license_paths(monkeypatch, tmp_path, frozen):
    """BA-AD-7, BA-AD-8: the app dir from source, ``sys._MEIPASS`` when frozen."""
    if frozen:
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    else:
        monkeypatch.delattr(sys, "frozen", raising=False)
    base = tmp_path if frozen else ROOT
    assert build.addon_source_dir() == base / "blender_addon" / "sethlans"
    assert build.license_file() == base / "LICENSE"


def test_package_init_imports_without_blender(monkeypatch):
    """BA-AD-5: the package ``__init__`` imports nothing from Blender at module level."""
    monkeypatch.setitem(sys.modules, "bpy", None)  # any ``import bpy`` now raises ImportError
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    spec = importlib.util.spec_from_file_location("_sethlans_addon_under_test", ADDON / "__init__.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert callable(module.register) and callable(module.unregister)
