# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Assemble the Unreal plugin zip for one series and platform (UP-PKG-3).

Standard library plus ``shared/``, no Django. The zip holds, under ``SethlansUnreal/``: the build's ``.uplugin``
with the version written and ``EnabledByDefault`` true; the build's ``Binaries/<Platform>/`` files; the shipped
``Source/`` C++ and ``Content/Python/`` code (with the stamp, ``_version.py`` and ``_build.py`` written); the
shared modules copied from the Blender add-on; ``LICENSE``. Written with :mod:`shared.deterministic_zip`.
"""
import io
import json
import os
import re
import zipfile
from pathlib import Path
from typing import Dict

from shared import blender_addon_build
from shared.deterministic_zip import zip_bytes
from shared.unreal.builds import SUPPORTED_SERIES
from shared.unreal_plugin_build import plugin_source_dir
from shared.unreal_plugin_build.entries import UPLUGIN
from shared.unreal_plugin_build.readiness import Readiness
from shared.unreal_plugin_digest import STAMP_FILE, stamp_text

ROOT = "SethlansUnreal/"
SOURCE_EXTENSIONS = frozenset({".h", ".hpp", ".cpp", ".inl", ".cs"})
SKIPPED_DIRS = frozenset({"__pycache__", "intermediate", "binaries"})
SHARED_MODULES = ("errors.py", "zip_names.py", "tls_client.py", "multipart.py", "client.py", "pairing.py", "store.py")
CORE_DIR = "Content/Python/sethlans_unreal/core/"
VERSION_MODULE = "Content/Python/sethlans_unreal/_version.py"
BUILD_MODULE = "Content/Python/sethlans_unreal/_build.py"
_VERSION_RE = re.compile(r"([0-9]+)\.([0-9]+)\.([0-9]+)")
_VERSION_LINE = re.compile(r'^VERSION = "[^"\r\n]*"', re.MULTILINE)
_DIGEST_LINE = re.compile(r'^SOURCE_DIGEST = "[^"\r\n]*"', re.MULTILINE)
_SERIES_LINE = re.compile(r"^SUPPORTED_SERIES = .*$", re.MULTILINE)


def _is_link(path) -> bool:
    return path.is_symlink() or path.is_junction()


def _wanted(rel: str, name: str) -> bool:
    suffix = Path(name).suffix
    if rel.startswith("Source/"):
        return suffix.casefold() in SOURCE_EXTENSIONS
    return rel.startswith("Content/Python/") and suffix == ".py"


def _walk(folder: Path, prefix: str, found: Dict[str, Path]) -> None:
    with os.scandir(folder) as entries:
        for entry in entries:
            rel = prefix + entry.name
            if entry.is_symlink() or entry.is_junction():
                raise ValueError(f"Link or junction in the plugin source: {rel}")
            if entry.is_dir(follow_symlinks=False):
                if not entry.name.startswith(".") and entry.name.casefold() not in SKIPPED_DIRS:
                    _walk(Path(entry.path), rel + "/", found)
            elif not entry.name.startswith(".") and entry.is_file(follow_symlinks=False) and _wanted(rel, entry.name):
                found[rel] = Path(entry.path)


def collect_sources(source_dir) -> Dict[str, bytes]:
    """The shipped source files to include, as plugin-relative name to bytes; a link raises ``ValueError``."""
    root = Path(source_dir)
    if _is_link(root) or _is_link(root.parent):
        raise ValueError(f"The plugin source folder or its parent is a link or junction: {root}")
    found: Dict[str, Path] = {}
    for top in ("Source", "Content"):
        if (root / top).is_dir():
            if _is_link(root / top):
                raise ValueError(f"Link or junction in the plugin source: {top}")
            _walk(root / top, top + "/", found)
    return {rel: path.read_bytes() for rel, path in found.items()}


def _replace_once(pattern, text: str, line: str, name: str) -> str:
    out, count = pattern.subn(lambda _m: line, text)
    if count != 1:
        raise ValueError(f"{name} must have exactly one {line.split(' =')[0]} line, found {count}")
    return out


def plugin_version_number(version: str) -> int:
    match = _VERSION_RE.fullmatch(version)
    if not match:
        raise ValueError(f"The plugin version is not MAJOR.MINOR.PATCH: {version!r}")
    major, minor, patch = (int(part) for part in match.groups())
    if max(major, minor, patch) >= 1000:
        raise ValueError(f"A part of the plugin version is 1000 or more: {version!r}")
    return major * 1000000 + minor * 1000 + patch


def _uplugin(raw: bytes, version: str) -> bytes:
    data = json.loads(raw.decode("utf-8"))
    data["VersionName"] = version
    data["Version"] = plugin_version_number(version)
    data["EnabledByDefault"] = True
    return (json.dumps(data, indent="\t") + "\n").encode("utf-8")


def _shared_modules() -> Dict[str, bytes]:
    core = blender_addon_build.addon_source_dir() / "core"
    out = {}
    for name in SHARED_MODULES:
        path = core / name
        if _is_link(path) or not path.is_file():
            raise ValueError(f"The shared module {name} is missing or a link: {path}")
        out[CORE_DIR + name] = path.read_bytes()
    return out


def _license() -> bytes:
    path = blender_addon_build.license_file()
    if _is_link(path) or not path.is_file():
        raise ValueError(f"The LICENSE file is missing or a link: {path}")
    return path.read_bytes()


def build_plugin_zip(series: str, platform: str, version: str, ready: Readiness) -> bytes:
    """Build the plugin zip for a ready series and platform; the same inputs give the same bytes."""
    if not ready.ready:
        raise ValueError("The build is not ready")
    if ready.info["platform"] != platform or ready.info.get("engine_series") != series:
        raise ValueError("The build is for another platform or engine series")
    digest = ready.info["source_digest"]
    plugin_version_number(version)
    members: Dict[str, bytes] = collect_sources(plugin_source_dir())
    members[STAMP_FILE] = stamp_text(digest).encode("utf-8")
    for needed in (VERSION_MODULE, BUILD_MODULE):
        if needed not in members:
            raise ValueError(f"The plugin source has no {needed}")
    version_text = _replace_once(_VERSION_LINE, members[VERSION_MODULE].decode("utf-8"), f'VERSION = "{version}"',
                                 "_version.py")
    members[VERSION_MODULE] = version_text.encode("utf-8")
    series_tuple = "(" + "".join(f'"{major}.{minor}", ' for major, minor in sorted(SUPPORTED_SERIES)).rstrip() + ")"
    build_text = members[BUILD_MODULE].decode("utf-8")
    build_text = _replace_once(_DIGEST_LINE, build_text, f'SOURCE_DIGEST = "{digest}"', "_build.py")
    build_text = _replace_once(_SERIES_LINE, build_text, f"SUPPORTED_SERIES = {series_tuple}", "_build.py")
    members[BUILD_MODULE] = build_text.encode("utf-8")
    for name, data in _shared_modules().items():
        if name in members:
            raise ValueError(f"The plugin source has its own {name}")
        members[name] = data
    with zipfile.ZipFile(io.BytesIO(ready.build_zip)) as zf:
        raw = zf.read(UPLUGIN)
        if json.loads(raw.decode("utf-8")).get("Installed") is not True:
            raise ValueError("The build's .uplugin is not an installed build (Installed is not true)")
        members[UPLUGIN] = _uplugin(raw, version)
        for name in ready.info["files"]:
            members[name] = zf.read(name)
    members["LICENSE"] = _license()
    return zip_bytes({ROOT + name: data for name, data in members.items()})
