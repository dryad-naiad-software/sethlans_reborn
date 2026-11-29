# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Check that the launcher's PyInstaller bundle carries no Qt and no tray (AC-21).

The launcher has no splash window and the tray is its own program
(``tray_helper.spec``, the one bundle that carries PySide6). The installed
app holds both, so this looks at the launcher's own onedir output
(``dist/launcher``) right after PyInstaller builds it.

Two places are checked:

* the files of the bundle: no ``PySide6`` / ``shiboken6`` folder, no Qt
  shared library (``Qt6*``, ``libQt6*``, ``QtCore*``, the PySide6 and
  shiboken6 libraries), no ``shared/tray`` or ``shared/run_tray`` file;
* the archive inside the launcher executable: pure-Python modules live in
  its PYZ, not as files, so no ``shared.tray``, ``shared.run_tray``,
  ``PySide6`` or ``shiboken6`` module may be listed there. Read with
  PyInstaller's own ``CArchiveReader``, which must be installed.

The names are written out here on purpose rather than taken from
``packaging/pyinstaller/tray_filter.py``: this check verifies that filter's
effect, so it does not share its code.

Usage:
    python tools/check_launcher_no_qt.py dist/launcher

Exit codes:
    0 = no Qt and no tray found
    1 = Qt or tray found (each finding is printed)
    2 = the bundle could not be checked (missing folder or executable,
        PyInstaller not installed, unreadable archive)
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

EXE_NAMES = ("run_launcher.exe", "run_launcher")
QT_FOLDERS = ("pyside6", "shiboken6")
QT_LIBRARY_PREFIXES = ("qt6", "libqt6", "qtcore", "pyside6", "libpyside6", "shiboken6", "libshiboken6")
QT_PACKAGES = ("PySide6", "shiboken6")
TRAY_MODULES = ("shared.tray", "shared.run_tray")


class CheckError(Exception):
    """The bundle could not be checked at all."""


def _is_module(name: str, roots: tuple[str, ...]) -> bool:
    return any(name == root or name.startswith(root + ".") for root in roots)


def _tray_path(parts: tuple[str, ...]) -> bool:
    """True for ``.../shared/tray[/...]`` and ``.../shared/run_tray[.*]``."""
    for index, part in enumerate(parts[:-1]):
        if part != "shared":
            continue
        child = parts[index + 1]
        if child == "tray" or child == "run_tray" or child.startswith("run_tray."):
            return True
    return False


def file_findings(bundle: Path) -> tuple[list[str], int]:
    """Qt and tray files in ``bundle``, and how many entries were looked at.

    A flagged folder is reported once; its contents are not walked.
    """
    findings: list[str] = []
    seen = 0
    for root, dirs, files in os.walk(bundle):
        here = Path(root).relative_to(bundle)
        kept = []
        for name in sorted(dirs):
            seen += 1
            rel = here / name
            if name.lower() in QT_FOLDERS:
                findings.append(f"Qt folder: {rel.as_posix()}/")
            elif name.lower().startswith(QT_LIBRARY_PREFIXES):
                findings.append(f"Qt library: {rel.as_posix()}/")
            elif _tray_path(rel.parts):
                findings.append(f"tray module: {rel.as_posix()}/")
            else:
                kept.append(name)
        dirs[:] = kept
        for name in sorted(files):
            seen += 1
            rel = here / name
            if name.lower().startswith(QT_LIBRARY_PREFIXES):
                findings.append(f"Qt library: {rel.as_posix()}")
            elif _tray_path(rel.parts):
                findings.append(f"tray module: {rel.as_posix()}")
    return findings, seen


def archive_names(exe: Path) -> list[str]:
    """Every entry of the executable's CArchive plus every module of its PYZ.

    Uses PyInstaller's reader (verified against PyInstaller 6.19.0):
    ``CArchiveReader(path).toc`` maps names to tuples ending in the
    typecode, and ``open_embedded_archive`` opens a ``PKG_ITEM_PYZ`` entry
    as a ``ZlibArchiveReader`` whose ``toc`` is keyed by module name.
    """
    try:
        from PyInstaller.archive.readers import PKG_ITEM_PYZ, ArchiveReadError, CArchiveReader
    except ImportError as exc:
        raise CheckError(f"PyInstaller is not installed, so {exe.name}'s archive cannot be read: {exc}") from exc
    try:
        package = CArchiveReader(str(exe))
        names = list(package.toc)
        pyz = [name for name, entry in package.toc.items() if entry[-1] == PKG_ITEM_PYZ]
        for name in pyz:
            names += list(package.open_embedded_archive(name).toc)
    except (ArchiveReadError, OSError, ValueError) as exc:
        raise CheckError(f"cannot read the PyInstaller archive in {exe}: {exc}") from exc
    if not pyz:
        raise CheckError(f"{exe} holds no PYZ archive; expected one (launcher.spec builds with noarchive=False)")
    return names


def archive_findings(names: list[str]) -> list[str]:
    """Qt and tray modules among the archive's entry names."""
    findings = []
    for name in sorted(set(names)):
        if _is_module(name, TRAY_MODULES):
            findings.append(f"tray module in archive: {name}")
        elif _is_module(name, QT_PACKAGES):
            findings.append(f"Qt module in archive: {name}")
        elif any(folder in name.lower() for folder in QT_FOLDERS):
            # e.g. PyInstaller's pyi_rth_pyside6 runtime hook: Qt was analysed in.
            findings.append(f"Qt hook in archive: {name}")
    return findings


def find_exe(bundle: Path) -> Path:
    for name in EXE_NAMES:
        if (bundle / name).is_file():
            return bundle / name
    raise CheckError(f"no launcher executable ({' or '.join(EXE_NAMES)}) in {bundle}")


def check(bundle: Path, read_archive=archive_names) -> tuple[list[str], str]:
    """All findings for ``bundle`` and a one-line summary of what was looked at."""
    if not bundle.is_dir():
        raise CheckError(f"launcher bundle folder not found: {bundle}")
    exe = find_exe(bundle)
    files, seen = file_findings(bundle)
    names = read_archive(exe)
    summary = f"{seen} files and folders, {len(names)} archive entries in {exe.name}"
    return files + archive_findings(names), summary


def main(argv=None, read_archive=archive_names) -> int:
    parser = argparse.ArgumentParser(description="Fail if the launcher's PyInstaller bundle holds Qt or the tray (AC-21).")
    parser.add_argument("bundle", type=Path, help="the launcher's onedir output, e.g. dist/launcher")
    args = parser.parse_args(argv)
    try:
        findings, summary = check(args.bundle, read_archive)
    except CheckError as exc:
        print(f"ERROR: {exc}")
        return 2
    if findings:
        print(f"FAIL: the launcher bundle {args.bundle} holds Qt or the tray (AC-21):")
        for finding in findings:
            print(f"  {finding}")
        print("launcher.spec must keep PySide6, shiboken6, shared.tray and shared.run_tray out "
              "(packaging/pyinstaller/tray_filter.py); only tray_helper.spec bundles Qt.")
        return 1
    print(f"OK: no Qt and no tray in {args.bundle} ({summary})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
