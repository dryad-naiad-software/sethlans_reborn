# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tests for ``tools/check_launcher_no_qt.py``, the CI check that the launcher's own
PyInstaller bundle carries no Qt and no tray (AC-21).

The bundle is a fake folder under ``tmp_path`` and the executable's archive reader is
replaced by a list of names, so nothing here needs PyInstaller. The real reader runs in
the "Launcher bundle has no Qt" step of ``build-installers.yml``.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "tools" / "check_launcher_no_qt.py"
CLEAN_MODULES = ["pyiboot01_bootstrap", "run_launcher", "PYZ.pyz", "launcher.running",
                 "shared.frozen_paths", "shared.tray_lookalike", "shared.trayless"]


def _load_tool():
    spec = importlib.util.spec_from_file_location("_check_launcher_no_qt_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tool = _load_tool()


def _bundle(root: Path, exe: str = "run_launcher.exe") -> Path:
    """A clean launcher onedir layout: the executable, _internal/ with Python and Caddy."""
    bundle = root / "launcher"
    internal = bundle / "_internal"
    (internal / "shared").mkdir(parents=True)
    (bundle / exe).write_bytes(b"exe")
    for name in ("python314.dll", "libpython3.14.so.1.0", "caddy.exe", "VERSION", "shared/notes.txt"):
        (internal / name).write_bytes(b"x")
    return bundle


def _run(bundle: Path, capsys, modules=CLEAN_MODULES) -> tuple[int, str]:
    code = tool.main([str(bundle)], read_archive=lambda exe: list(modules))
    return code, capsys.readouterr().out


@pytest.mark.parametrize("exe", ["run_launcher.exe", "run_launcher"])
def test_clean_bundle_passes(tmp_path, capsys, exe):
    """AC-21: a launcher bundle with no Qt and no tray passes on every OS's executable
    name, and lookalike module names (shared.tray_lookalike) are not flagged."""
    code, out = _run(_bundle(tmp_path, exe), capsys)
    assert code == 0, out
    assert out.startswith("OK: no Qt and no tray in ")
    assert f"archive entries in {exe}" in out


@pytest.mark.parametrize(("leftover", "finding"), [
    ("_internal/PySide6/QtCore.pyd", "Qt folder: _internal/PySide6/"),
    ("_internal/shiboken6/shiboken6.abi3.dll", "Qt folder: _internal/shiboken6/"),
    ("_internal/Qt6Core.dll", "Qt library: _internal/Qt6Core.dll"),
    ("_internal/libQt6Core.so.6", "Qt library: _internal/libQt6Core.so.6"),
    ("_internal/QtCore.framework/QtCore", "Qt library: _internal/QtCore.framework/"),
    ("_internal/libpyside6.abi3.so.6.11", "Qt library: _internal/libpyside6.abi3.so.6.11"),
    ("_internal/shared/tray/app.pyc", "tray module: _internal/shared/tray/"),
    ("_internal/shared/run_tray.pyc", "tray module: _internal/shared/run_tray.pyc"),
])
def test_qt_or_tray_file_fails(tmp_path, capsys, leftover, finding):
    """AC-21: each kind of Qt or tray file in the bundle fails the check and is named,
    a flagged folder once (not every file under it)."""
    bundle = _bundle(tmp_path)
    (bundle / leftover).parent.mkdir(parents=True, exist_ok=True)
    (bundle / leftover).write_bytes(b"x")
    code, out = _run(bundle, capsys)
    assert code == 1
    assert out.startswith(f"FAIL: the launcher bundle {bundle} holds Qt or the tray (AC-21):")
    assert [line.strip() for line in out.splitlines() if line.startswith("  ")] == [finding]


@pytest.mark.parametrize(("module", "finding"), [
    ("shared.tray", "tray module in archive: shared.tray"),
    ("shared.tray.app", "tray module in archive: shared.tray.app"),
    ("shared.run_tray", "tray module in archive: shared.run_tray"),
    ("PySide6.QtCore", "Qt module in archive: PySide6.QtCore"),
    ("shiboken6", "Qt module in archive: shiboken6"),
    ("pyi_rth_pyside6", "Qt hook in archive: pyi_rth_pyside6"),
])
def test_qt_or_tray_module_in_archive_fails(tmp_path, capsys, module, finding):
    """AC-21: pure-Python modules live in the executable's PYZ, not as files, so a tray
    or Qt module listed there fails the check and is named."""
    code, out = _run(_bundle(tmp_path), capsys, modules=[*CLEAN_MODULES, module])
    assert code == 1
    assert f"  {finding}\n" in out


def _unreadable(exe):
    raise tool.CheckError(f"cannot read the PyInstaller archive in {exe}")


@pytest.mark.parametrize(("break_it", "message"), [
    ("no_folder", "launcher bundle folder not found"),
    ("no_exe", "no launcher executable (run_launcher.exe or run_launcher)"),
    ("unreadable", "cannot read the PyInstaller archive"),
])
def test_unchecked_bundle_errors(tmp_path, capsys, break_it, message):
    """AC-21: a bundle that cannot be checked fails loudly (exit 2), never passes."""
    bundle = _bundle(tmp_path)
    if break_it == "no_folder":
        bundle = tmp_path / "missing"
    elif break_it == "no_exe":
        (bundle / "run_launcher.exe").unlink()
    read = _unreadable if break_it == "unreadable" else (lambda exe: list(CLEAN_MODULES))
    code = tool.main([str(bundle)], read_archive=read)
    out = capsys.readouterr().out
    assert code == 2
    assert out.startswith(f"ERROR: {message}")


class _ArchiveReadError(Exception):
    pass


def _fake_readers(toc, pyz_toc):
    """A stand-in for ``PyInstaller.archive.readers`` with only the names the tool uses,
    as they exist in PyInstaller 6.19.0 (``CArchiveReader``, its ``toc`` and
    ``open_embedded_archive``, ``PKG_ITEM_PYZ``, ``ArchiveReadError``)."""
    class CArchiveReader:
        def __init__(self, filename):
            if toc is None:
                raise _ArchiveReadError("Could not find COOKIE magic pattern!")
            self.toc = toc

        def open_embedded_archive(self, name):
            return type("ZlibArchiveReader", (), {"toc": pyz_toc})()

    module = type(sys)("PyInstaller.archive.readers")
    module.CArchiveReader, module.PKG_ITEM_PYZ, module.ArchiveReadError = CArchiveReader, "z", _ArchiveReadError
    return module


@pytest.mark.parametrize(("toc", "expected"), [
    ({"run_launcher": (0, 1, 1, 0, "s"), "PYZ.pyz": (1, 1, 1, 0, "z")},
     ["run_launcher", "PYZ.pyz", "shared.frozen_paths", "shared.tray"]),
    ({"run_launcher": (0, 1, 1, 0, "s")}, "holds no PYZ archive"),
    (None, "cannot read the PyInstaller archive"),
    ("no PyInstaller", "PyInstaller is not installed"),
])
def test_archive_names_lists_carchive_and_pyz(tmp_path, monkeypatch, toc, expected):
    """AC-21: the modules of a onedir bundle are read from the PYZ inside the executable;
    an executable with no PYZ, an unreadable one, or no PyInstaller is an error, not a pass."""
    readers = None if toc == "no PyInstaller" else _fake_readers(toc, {"shared.frozen_paths": 0, "shared.tray": 0})
    monkeypatch.setitem(sys.modules, "PyInstaller.archive.readers", readers)
    if isinstance(expected, list):
        assert tool.archive_names(tmp_path / "run_launcher") == expected
    else:
        with pytest.raises(tool.CheckError, match=expected):
            tool.archive_names(tmp_path / "run_launcher")
