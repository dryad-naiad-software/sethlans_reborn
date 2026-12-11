# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Data files the manager bundle needs for the Blender add-on download.

``shared.blender_addon_build`` builds the add-on zip, when frozen, from
``sys._MEIPASS / 'blender_addon' / 'sethlans'``, puts
``sys._MEIPASS / 'LICENSE'`` in it and stamps the version that
``shared.version.get_version()`` reads from ``sys._MEIPASS / 'VERSION'``.
:func:`manager_addon_datas` returns the ``Analysis(datas=...)`` entries
that put those three there (destination ``'.'`` is ``sys._MEIPASS``).
Without ``VERSION`` the frozen manager reports ``0.0.0+unknown`` and the
add-on download refuses to build.

The add-on files are exactly the zip's file set, from
``shared.blender_addon_build.collect_sources`` (standard library only):
PyInstaller copies a linked file as a plain file, which the runtime link
check could no longer see, so a link or junction in the source stops the
build here. A missing file stops it too.

Imported by module name from ``packaging/pyinstaller`` (like
``version_info``), so it must stay free of PyInstaller imports; the
project import happens inside the function, with the project root on
``sys.path``.
"""

from __future__ import annotations

import sys
from pathlib import Path, PurePosixPath
from typing import List, Tuple

ADDON_REL = Path("blender_addon") / "sethlans"


def _addon_files(project_root: Path) -> List[Tuple[str, str]]:
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))
    from shared.blender_addon_build import AddonBuildError, collect_sources
    try:
        found = collect_sources(project_root / ADDON_REL)
    except AddonBuildError as exc:
        raise SystemExit(f"Blender add-on source not bundled: {exc}") from exc
    return [(str(path), str(ADDON_REL.joinpath(*PurePosixPath(member).parent.parts)))
            for member, path in sorted(found.items())]


def manager_addon_datas(project_root: Path) -> List[Tuple[str, str]]:
    """Return ``(source, destination dir)`` pairs for VERSION, LICENSE and the add-on."""
    version = project_root / "VERSION"
    license_file = project_root / "LICENSE"
    for required in (version, license_file):
        if not required.is_file():
            raise SystemExit(f"{required} not found; the manager bundle needs it.")
    return [(str(version), "."), (str(license_file), ".")] + _addon_files(project_root)


def unreal_plugin_datas(project_root: Path) -> List[Tuple[str, str]]:
    """Return ``(source, destination dir)`` pairs for the Unreal plugin (UP-PKG-4).

    The source folder and the committed pins file always; the fetched ``prebuilt/`` folder only when it exists
    (a source checkout has none). The manager finds them under ``sys._MEIPASS / 'unreal_plugin'`` when frozen.
    """
    folder = project_root / "unreal_plugin"
    datas = [(str(folder / "SethlansUnreal"), "unreal_plugin/SethlansUnreal"),
             (str(folder / "prebuilt-pins.json"), "unreal_plugin")]
    if (folder / "prebuilt").is_dir():
        datas.append((str(folder / "prebuilt"), "unreal_plugin/prebuilt"))
    return datas
