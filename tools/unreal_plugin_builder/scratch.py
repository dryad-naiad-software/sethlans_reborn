# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The build's scratch folder (UP-BLD-3): checks on ``--work``, a fresh plugin copy per build with its stamp file at
the same paths every time, and UnrealBuildTool's ``BuildConfiguration.xml`` in the redirected per-user folder."""
import os
import re
import shutil
from pathlib import Path
from xml.sax.saxutils import escape

from tools.unreal_plugin_builder.errors import BuildRefused

STAMP_RELPATH = Path("Source") / "SethlansUnreal" / "Private" / "SethlansBuildStamp.inl"
STAMP_TEXT = ("// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC\n//\n"
              "// SPDX-License-Identifier: GPL-2.0-or-later\n\n"
              '#define SETHLANS_BUILD_STAMP TEXT("{digest}")\n')
DIGEST_RE = re.compile(r"^[0-9a-f]{64}\Z")
PROTECTED_PART = "unreal projects"
WORK_PATH_RE = re.compile(r"^[A-Za-z0-9._:/\\-]+\Z")
# The accelerator's root moves out of the shared ProgramData folder and its remote help is off
# (``UnrealBuildAcceleratorConfig.cs``, ``UBAExecutor.cs``).
UBT_XML = ('<?xml version="1.0" encoding="utf-8" ?>\n'
           '<Configuration xmlns="https://www.unrealengine.com/BuildConfiguration">\n'
           '  <UnrealBuildAccelerator>\n    <RootDir>{root}</RootDir>\n    <Host>127.0.0.1</Host>\n'
           '    <bDisableRemote>true</bDisableRemote>\n'
           '  </UnrealBuildAccelerator>\n</Configuration>\n')


def _key(path) -> Path:
    return Path(os.path.normcase(os.path.realpath(path)))


def _inside(path: Path, parent: Path) -> bool:
    return path == parent or parent in path.parents


def check_work_dir(work, engine_root, plugin_root) -> Path:
    """Refuse a ``--work`` folder that is not new or empty, whose resolved path holds anything but letters, digits
    and ``. _ : / \\ -`` (so no whitespace; ``RunUAT.bat`` goes through cmd.exe), or that lies in the engine, the
    repository's plugin folder or any ``Unreal Projects`` folder (any case). Returns the resolved path: every later
    argument, file and match uses this one spelling."""
    resolved = os.path.realpath(work)
    path = _key(resolved)
    if any(part.casefold() == PROTECTED_PART for part in path.parts):
        raise BuildRefused(f"the work folder {resolved} is inside an Unreal Projects folder")
    if not WORK_PATH_RE.match(resolved):
        raise BuildRefused(f"the work folder {resolved} must match {WORK_PATH_RE.pattern} (no whitespace or shell "
                           "characters: -Script= is read up to the first space and RunUAT.bat runs under cmd.exe)")
    for label, parent in (("the engine folder", engine_root), ("the repository's plugin folder", plugin_root)):
        if _inside(path, _key(parent)):
            raise BuildRefused(f"the work folder {resolved} is inside {label}")
    if os.path.lexists(resolved) and (not os.path.isdir(resolved) or os.listdir(resolved)):
        raise BuildRefused(f"the work folder {resolved} exists and is not empty")
    return Path(resolved)


def write_stamp(plugin_copy, digest) -> None:
    if not DIGEST_RE.match(digest):
        raise ValueError("the stamp must be a 64-digit lowercase hex digest")
    (Path(plugin_copy) / STAMP_RELPATH).write_text(STAMP_TEXT.format(digest=digest), encoding="utf-8", newline="\n")


def fresh_build_folder(work, plugin_dir, digest):
    """Delete ``<work>/build`` and copy the plugin to ``build/SethlansUnreal`` (stamp written). Both builds use the
    same two paths (``build/SethlansUnreal``, ``build/package``): debug info and build ids carry absolute paths.
    Returns ``(source folder, package folder)``; the package folder is made by ``BuildPlugin``."""
    build = Path(work) / "build"
    shutil.rmtree(build, ignore_errors=True)
    src = build / "SethlansUnreal"
    shutil.copytree(plugin_dir, src, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    write_stamp(src, digest)
    return src, build / "package"


def config_base(platform, env) -> str:
    """The redirected per-user config folder UBT reads: Roaming AppData on Windows, ``XDG_CONFIG_HOME`` on Linux."""
    key = "APPDATA" if platform == "Win64" else "XDG_CONFIG_HOME"
    if not env.get(key):
        raise BuildRefused(f"the build environment has no {key} for {platform}")
    return env[key]


def write_ubt_config(appdata, uba_root) -> Path:
    """``<APPDATA>/Unreal Engine/UnrealBuildTool/BuildConfiguration.xml`` of the redirected per-user folder."""
    folder = Path(appdata) / "Unreal Engine" / "UnrealBuildTool"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "BuildConfiguration.xml"
    path.write_text(UBT_XML.format(root=escape(str(uba_root))), encoding="utf-8", newline="\n")
    return path
