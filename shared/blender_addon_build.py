# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build the Blender add-on zip from the add-on source shipped with the manager.

Standard library only, no Django: the manager's download view and
``tools/build_blender_addon.py`` both call :func:`build_addon_zip`.

The zip holds, at its root:

- ``blender_manifest.toml``, with its ``version = "..."`` line set to the
  Sethlans version;
- every ``*.py`` file of the add-on folder, at its relative path, with
  ``_version.py``'s ``VERSION = "..."`` line set to the same version;
- the repository ``LICENSE`` as ``LICENSE``.

Never ``__pycache__``, tests (``tests``/``test`` folders, ``test_*.py``,
``*_test.py``, ``conftest.py``), hidden names (starting with ``.``) or any
other file type; the skip names compare case-insensitively, while ``.py``
must match exactly (Blender imports no ``x.PY``). A symbolic link or
junction anywhere in the add-on folder (also inside skipped folders, and the
folder and its parent themselves) fails the build, so a stray link cannot pull
another file into a zip every user can download. The writer is
:mod:`shared.deterministic_zip`, so the same source and version give the
same bytes.

Errors (all :class:`AddonBuildError`):

- :class:`AddonSourceMissing`: the add-on folder, its manifest or the
  ``LICENSE`` file is not there (the add-on is not part of this install);
- :class:`AddonVersionInvalid`: the version is not ``MAJOR.MINOR.PATCH``
  (for example the ``0.0.0+unknown`` fallback of ``get_version()``);
- :class:`AddonSourceInvalid`: a link or junction, or a manifest or
  ``_version.py`` without exactly one version line.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Dict, Optional, Union

from shared.deterministic_zip import zip_bytes
from shared.frozen_paths import get_app_dir, is_frozen
from shared.version import get_version

MANIFEST_NAME = "blender_manifest.toml"
VERSION_MODULE = "_version.py"
LICENSE_NAME = "LICENSE"

VERSION_RE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
_MANIFEST_VERSION_RE = re.compile(r'^(version = ")[^"\r\n]*(")', re.MULTILINE)
_MODULE_VERSION_RE = re.compile(r'^(VERSION = ")[^"\r\n]*(")', re.MULTILINE)
_SKIPPED_DIRS = frozenset({"__pycache__", "tests", "test"})
_SKIPPED_FILES = frozenset({"conftest.py"})

PathLike = Union[str, "os.PathLike[str]"]


class AddonBuildError(Exception):
    """The add-on zip cannot be built."""


class AddonSourceMissing(AddonBuildError):
    """The add-on source (folder, manifest or ``LICENSE``) is not part of this install."""


class AddonVersionInvalid(AddonBuildError):
    """The version is not plain ``MAJOR.MINOR.PATCH``."""


class AddonSourceInvalid(AddonBuildError):
    """The add-on source is there but unsafe or malformed (a link, a bad version line)."""


def _bundle_root() -> Path:
    """``sys._MEIPASS`` when frozen, else the app dir (the repo, or ``/app`` in Docker)."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", ""))
    return get_app_dir()


def addon_source_dir() -> Path:
    """Return the add-on source folder: ``<app dir or sys._MEIPASS>/blender_addon/sethlans``."""
    return _bundle_root() / "blender_addon" / "sethlans"


def license_file() -> Path:
    """Return the repository ``LICENSE``: ``<app dir or sys._MEIPASS>/LICENSE``."""
    return _bundle_root() / LICENSE_NAME


def check_version(version: str) -> str:
    """Return ``version`` when it is ``MAJOR.MINOR.PATCH`` (ASCII digits), else raise."""
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        raise AddonVersionInvalid(f"The add-on version is not MAJOR.MINOR.PATCH: {version!r}")
    return version


def _is_link(path: Union[Path, os.DirEntry]) -> bool:
    return path.is_symlink() or path.is_junction()


def _skipped_dir(name: str) -> bool:
    """Hidden, ``__pycache__`` or tests folder; case-insensitive, as NTFS and APFS are."""
    return name.startswith(".") or name.lower() in _SKIPPED_DIRS


def _member_name(rel: str, name: str) -> Optional[str]:
    """The zip member name for the file at ``rel``, or ``None`` when it is not shipped.

    Skip names compare case-insensitively, so ``TEST_x.py`` and ``x_Test.py``
    are skipped; the ``.py`` suffix must match exactly. The root manifest is
    stored under its canonical name whatever its case.
    """
    lowered = name.lower()
    if name.startswith(".") or lowered in _SKIPPED_FILES:
        return None
    if rel.lower() == MANIFEST_NAME:
        return MANIFEST_NAME
    if not name.endswith(".py") or lowered.startswith("test_") or lowered.endswith("_test.py"):
        return None
    return rel


def _add(found: Dict[str, Path], member: str, path: Path) -> None:
    if member in found:
        raise AddonSourceInvalid(f"Two files in the add-on source give the zip member {member}")
    found[member] = path


def _scan(folder: Path, prefix: str, include: bool, found: Dict[str, Path]) -> None:
    """Add wanted files under ``folder`` to ``found``; raise on any link or junction."""
    with os.scandir(folder) as entries:
        for entry in entries:
            rel = prefix + entry.name
            if _is_link(entry):
                raise AddonSourceInvalid(f"Link or junction in the add-on source: {rel}")
            if entry.is_dir(follow_symlinks=False):
                keep = include and not _skipped_dir(entry.name)
                _scan(Path(entry.path), rel + "/", keep, found)
                continue
            member = _member_name(rel, entry.name) if include else None
            if member is not None and entry.is_file(follow_symlinks=False):
                _add(found, member, Path(entry.path))


def collect_sources(source_dir: PathLike) -> Dict[str, Path]:
    """Return the add-on files to ship, as zip member name to file path.

    Raises :class:`AddonSourceMissing` when the folder or its manifest is
    missing and :class:`AddonSourceInvalid` on a link or junction (the
    folder itself and its parent, ``blender_addon/``, included).
    """
    root = Path(source_dir)
    if _is_link(root) or _is_link(root.parent):
        raise AddonSourceInvalid(f"The add-on source folder or its parent is a link or junction: {root}")
    if not root.is_dir():
        raise AddonSourceMissing(f"The add-on source folder is missing: {root}")
    found: Dict[str, Path] = {}
    _scan(root, "", True, found)
    if MANIFEST_NAME not in found:
        raise AddonSourceMissing(f"The add-on source has no {MANIFEST_NAME}: {root}")
    if VERSION_MODULE not in found:
        raise AddonSourceInvalid(f"The add-on source has no {VERSION_MODULE}: {root}")
    return found


def _set_version(data: bytes, pattern: re.Pattern, version: str, name: str) -> bytes:
    text, count = pattern.subn(lambda m: f"{m.group(1)}{version}{m.group(2)}", data.decode("utf-8"))
    if count != 1:
        raise AddonSourceInvalid(f"{name} must have exactly one version line, found {count}")
    return text.encode("utf-8")


def _read_license(path: Path) -> bytes:
    if _is_link(path):
        raise AddonSourceInvalid(f"The LICENSE file is a link or junction: {path}")
    if not path.is_file():
        raise AddonSourceMissing(f"The LICENSE file is missing: {path}")
    return path.read_bytes()


def build_addon_zip(version: Optional[str] = None, source_dir: Optional[PathLike] = None,
                    license_path: Optional[PathLike] = None) -> bytes:
    """Build the add-on zip and return its bytes.

    ``version`` defaults to :func:`shared.version.get_version`,
    ``source_dir`` to :func:`addon_source_dir` and ``license_path`` to
    :func:`license_file`. The source is checked before the version, so a
    missing add-on raises :class:`AddonSourceMissing` even when the version
    is bad too. See the module docstring for the errors.
    """
    files = collect_sources(addon_source_dir() if source_dir is None else source_dir)
    license_data = _read_license(license_file() if license_path is None else Path(license_path))
    version = check_version(get_version() if version is None else version)
    members = {name: path.read_bytes() for name, path in files.items()}
    members[MANIFEST_NAME] = _set_version(members[MANIFEST_NAME], _MANIFEST_VERSION_RE,
                                          version, MANIFEST_NAME)
    members[VERSION_MODULE] = _set_version(members[VERSION_MODULE], _MODULE_VERSION_RE,
                                           version, VERSION_MODULE)
    members[LICENSE_NAME] = license_data
    return zip_bytes(members)


__all__ = [
    "AddonBuildError",
    "AddonSourceInvalid",
    "AddonSourceMissing",
    "AddonVersionInvalid",
    "LICENSE_NAME",
    "MANIFEST_NAME",
    "VERSION_MODULE",
    "addon_source_dir",
    "build_addon_zip",
    "check_version",
    "collect_sources",
    "license_file",
]
