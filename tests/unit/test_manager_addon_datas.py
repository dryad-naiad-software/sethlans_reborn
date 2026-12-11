# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``packaging/pyinstaller/addon_datas.py``: what the frozen manager ships for the add-on (BA-AD-8).

Needs no PyInstaller (the helper is plain Python), so it runs everywhere. The
helper puts the project root on ``sys.path``; each test restores it.
"""

import ast
import importlib.util
import io
import sys
import zipfile
from pathlib import Path, PurePosixPath

import pytest

from shared.blender_addon_build import build_addon_zip
from tests.unit.shared._addon_source_helpers import ROOT, copy_addon, link_dir

ADDON_REL = Path("blender_addon") / "sethlans"


def _load():
    spec = importlib.util.spec_from_file_location(
        "_addon_datas_under_test", ROOT / "packaging" / "pyinstaller" / "addon_datas.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


addon_datas = _load()


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A project root with VERSION, LICENSE and an add-on copy holding a cache, a test and a hidden file."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    (tmp_path / "VERSION").write_text("1.2.3\n")
    (tmp_path / "LICENSE").write_text("licence text\n")
    addon = copy_addon(tmp_path / ADDON_REL)
    for rel in ("core/net.py", "__pycache__/x.pyc", "core/__pycache__/net.py", "tests/t.py", ".hidden.py"):
        (addon / rel).parent.mkdir(parents=True, exist_ok=True)
        (addon / rel).write_text("X = 1\n")
    return tmp_path


def _as_members(datas):
    """Zip member names for the add-on entries (source name under its destination folder)."""
    return {str(PurePosixPath(Path(dest).relative_to(ADDON_REL).as_posix()) / Path(src).name)
            for src, dest in datas if dest != "."}


def test_addon_entries_are_exactly_the_zip_files(project):
    """BA-AD-8: VERSION and LICENSE at the bundle root; the add-on entries are the zip's file set."""
    datas = addon_datas.manager_addon_datas(project)
    assert datas[:2] == [(str(project / "VERSION"), "."), (str(project / "LICENSE"), ".")]
    data = build_addon_zip("1.2.3", source_dir=project / ADDON_REL, license_path=project / "LICENSE")
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert _as_members(datas) == set(zf.namelist()) - {"LICENSE"}
    assert "core/net.py" in _as_members(datas)


@pytest.mark.parametrize("missing", ["VERSION", "LICENSE"])
def test_a_missing_root_file_stops_the_build(project, missing):
    """BA-AD-8: without VERSION or LICENSE the bundle is not built."""
    (project / missing).unlink()
    with pytest.raises(SystemExit, match="not found"):
        addon_datas.manager_addon_datas(project)


def test_a_missing_manifest_stops_the_build(project):
    """BA-AD-8: an add-on without its manifest is not bundled."""
    (project / ADDON_REL / "blender_manifest.toml").unlink()
    with pytest.raises(SystemExit, match="Blender add-on source not bundled"):
        addon_datas.manager_addon_datas(project)


@pytest.mark.parametrize("kind", ["junction", "symlink"])
def test_a_link_in_the_addon_stops_the_build(project, tmp_path, kind):
    """BA-AD-8: a link in the source stops the bundle, since PyInstaller would copy it as a plain file."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.py").write_text("SECRET = 1\n")
    link_dir(kind, project / ADDON_REL / "extra", outside)
    with pytest.raises(SystemExit, match="Blender add-on source not bundled"):
        addon_datas.manager_addon_datas(project)


def _top_level_index(body, matches):
    return next((i for i, node in enumerate(body) if matches(node)), None)


def test_manager_spec_bundles_version_and_addon():
    """#445, BA-AD-8: manager.spec adds the helper's VERSION, LICENSE and add-on entries before Analysis.

    Read with ``ast`` (a comment does not count); needs no PyInstaller, so it is
    not in ``pyinstaller_specs/``, which is skipped without it.
    """
    body = ast.parse((ROOT / "packaging" / "pyinstaller" / "manager.spec").read_text(encoding="utf-8")).body
    imported = _top_level_index(body, lambda n: isinstance(n, ast.ImportFrom) and n.module == "addon_datas"
                                and "manager_addon_datas" in [a.name for a in n.names])
    added = _top_level_index(body, lambda n: isinstance(n, ast.AugAssign)
                             and ast.unparse(n) == "datas += manager_addon_datas(PROJECT_ROOT)")
    analysis = _top_level_index(body, lambda n: isinstance(n, ast.Assign) and isinstance(n.value, ast.Call)
                                and ast.unparse(n.value.func) == "Analysis")
    assert None not in (imported, added, analysis), (imported, added, analysis)
    assert imported < added < analysis


def test_the_real_tree_is_bundled(monkeypatch):
    """BA-AD-8: the repo layout satisfies the helper (VERSION, LICENSE, manifest, no links)."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    sources = {src for src, _ in addon_datas.manager_addon_datas(ROOT)}
    assert {str(ROOT / "VERSION"), str(ROOT / "LICENSE"),
            str(ROOT / ADDON_REL / "blender_manifest.toml"), str(ROOT / ADDON_REL / "_version.py")} <= sources


def test_manager_spec_bundles_the_unreal_plugin():
    """UP-PKG-4: manager.spec adds ``unreal_plugin_datas`` (read with ``ast``) before Analysis."""
    body = ast.parse((ROOT / "packaging" / "pyinstaller" / "manager.spec").read_text(encoding="utf-8")).body
    imported = _top_level_index(body, lambda n: isinstance(n, ast.ImportFrom) and n.module == "addon_datas"
                                and "unreal_plugin_datas" in [a.name for a in n.names])
    added = _top_level_index(body, lambda n: isinstance(n, ast.AugAssign)
                             and ast.unparse(n) == "datas += unreal_plugin_datas(PROJECT_ROOT)")
    analysis = _top_level_index(body, lambda n: isinstance(n, ast.Assign) and isinstance(n.value, ast.Call)
                                and ast.unparse(n.value.func) == "Analysis")
    assert None not in (imported, added, analysis), (imported, added, analysis)
    assert imported < added < analysis


@pytest.mark.parametrize("with_prebuilt", [False, True])
def test_unreal_plugin_datas_ships_source_and_pins_and_prebuilt_only_when_present(tmp_path, with_prebuilt):
    """UP-PKG-4: the source folder and the pins file always; ``prebuilt/`` only when that folder exists."""
    folder = tmp_path / "unreal_plugin"
    if with_prebuilt:
        (folder / "prebuilt").mkdir(parents=True)
    expected = [(str(folder / "SethlansUnreal"), "unreal_plugin/SethlansUnreal"),
                (str(folder / "prebuilt-pins.json"), "unreal_plugin")]
    if with_prebuilt:
        expected.append((str(folder / "prebuilt"), "unreal_plugin/prebuilt"))
    assert _load().unreal_plugin_datas(tmp_path) == expected
