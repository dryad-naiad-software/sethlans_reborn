# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``shared.blender_addon_build`` on broken copies of the add-on source (BA-AD-7).

Each test works on a ``tmp_path`` copy; the real ``blender_addon/sethlans`` is
never changed. Junctions need no link rights on Windows; a symlink case skips
where the account cannot make symlinks.
"""

import io
import os
import shutil
import tomllib
import zipfile

import pytest

from shared.blender_addon_build import AddonSourceInvalid, AddonSourceMissing, build_addon_zip
from tests.unit.shared._addon_source_helpers import case_sensitive_dir, copy_addon, link_dir

VERSION = "1.2.3"


@pytest.fixture
def addon(tmp_path):
    """A copy of the add-on source plus a LICENSE, under ``tmp_path``."""
    source = copy_addon(tmp_path / "src" / "sethlans")
    license_path = tmp_path / "src" / "LICENSE"
    license_path.write_bytes(b"licence text\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.py").write_text("SECRET = 1\n")
    return source, license_path, outside


def _build(source, license_path):
    return build_addon_zip(VERSION, source_dir=source, license_path=license_path)


def _members(data):
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return {name: zf.read(name) for name in zf.namelist()}


@pytest.mark.parametrize("rel, shipped", [
    ("extra/zz_probe.py", True),
    ("__pycache__/zz_probe.py", False),
    ("__PYCACHE__/zz_probe.py", False),
    ("extra/__pycache__/zz_probe.py", False),
    ("tests/zz_probe.py", False),
    ("Tests/zz_probe.py", False),
    ("extra/TEST/zz_probe.py", False),
    ("test_zz_probe.py", False),
    ("TEST_zz_probe.py", False),
    ("zz_probe_Test.py", False),
    ("zz_probe_Test.PY", False),
    ("Conftest.py", False),
    ("zz_probe.PY", False),
    (".zz_probe.py", False),
    (".git/zz_probe.py", False),
    ("README.md", False),
    ("extra/blender_manifest.toml", False),
])
def test_only_allowed_files_are_shipped(addon, rel, shipped):
    """BA-AD-7 (test 6): ``*.py`` ships at its path; caches, tests (any case), hidden and other files never."""
    source, license_path, _ = addon
    base = set(_members(_build(source, license_path)))
    target = source / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("X = 1\n")
    assert set(_members(_build(source, license_path))) == (base | {rel} if shipped else base)


def test_manifest_in_any_case_ships_under_its_canonical_name(addon):
    """BA-AD-7: the root manifest is found whatever its case and stored as ``blender_manifest.toml``."""
    source, license_path, _ = addon
    (source / "blender_manifest.toml").rename(source / "Blender_Manifest.TOML")
    members = _members(_build(source, license_path))
    assert "Blender_Manifest.TOML" not in members
    assert tomllib.loads(members["blender_manifest.toml"].decode("utf-8"))["version"] == VERSION


def test_two_files_for_one_member_raise(addon):
    """BA-AD-7: two manifests differing only in case (case-sensitive disks) fail the build."""
    source, license_path, _ = addon
    if not case_sensitive_dir(source):
        pytest.skip("this disk folds case; two such names cannot exist")
    shutil.copy(source / "blender_manifest.toml", source / "BLENDER_MANIFEST.toml")
    with pytest.raises(AddonSourceInvalid, match="Two files"):
        _build(source, license_path)


def _remove_folder(source, license_path):
    shutil.rmtree(source)


def _folder_is_a_file(source, license_path):
    shutil.rmtree(source)
    source.write_text("not a folder\n")


def _remove(name):
    return lambda source, license_path: (source / name).unlink()


def _remove_license(source, license_path):
    license_path.unlink()


def _rewrite(name, old, new):
    def change(source, license_path):
        path = source / name
        path.write_text(path.read_text().replace(old, new))
    return change


@pytest.mark.parametrize("breaks, error", [
    (_remove_folder, AddonSourceMissing),
    (_folder_is_a_file, AddonSourceMissing),
    (_remove("blender_manifest.toml"), AddonSourceMissing),
    (_remove_license, AddonSourceMissing),
    (_remove("_version.py"), AddonSourceInvalid),
    (_rewrite("blender_manifest.toml", "\nversion = ", "\nrelease = "), AddonSourceInvalid),
    (_rewrite("blender_manifest.toml", "\nname = ", '\nversion = "9.9.9"\nname = '), AddonSourceInvalid),
    (_rewrite("_version.py", "\nVERSION = ", "\nVERSION_TEXT = "), AddonSourceInvalid),
], ids=["no-folder", "folder-is-file", "no-manifest", "no-license", "no-version-module",
        "manifest-no-version-line", "manifest-two-version-lines", "module-no-version-line"])
def test_missing_or_malformed_source_raises(addon, breaks, error):
    """BA-AD-7: a missing folder, manifest or LICENSE, or a bad version line, fails loudly."""
    source, license_path, _ = addon
    breaks(source, license_path)
    with pytest.raises(error):
        _build(source, license_path)


@pytest.mark.parametrize("kind", ["junction", "symlink"])
@pytest.mark.parametrize("where", ["inside", "skipped-folder", "under-skipped-folder", "root", "parent"])
def test_a_folder_link_anywhere_raises(addon, tmp_path, kind, where):
    """BA-AD-7 (test 6): a junction or folder symlink in, at or just above the source fails the build."""
    source, license_path, outside = addon
    if where == "root":
        link_dir(kind, tmp_path / "linked_sethlans", source)
        source = tmp_path / "linked_sethlans"
    elif where == "parent":
        link_dir(kind, tmp_path / "linked_src", source.parent)
        source = tmp_path / "linked_src" / "sethlans"
    else:
        link = source / {"inside": "extra", "skipped-folder": "__pycache__",
                         "under-skipped-folder": "tests/inner"}[where]
        link.parent.mkdir(exist_ok=True)
        link_dir(kind, link, outside)
    with pytest.raises(AddonSourceInvalid):
        _build(source, license_path)


@pytest.mark.parametrize("which", ["source-file", "license"])
def test_a_file_symlink_raises(addon, which):
    """BA-AD-7 (test 6): a symlinked add-on file or LICENSE fails the build."""
    source, license_path, outside = addon
    link = source / "extra.py" if which == "source-file" else license_path.with_name("LICENSE.link")
    try:
        os.symlink(outside / "secret.py", link)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot make a symlink here: {exc}")
    with pytest.raises(AddonSourceInvalid):
        _build(source, link if which == "license" else license_path)
