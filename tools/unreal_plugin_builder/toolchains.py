# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pinned engine build and toolchain per engine series and platform (UP-BLD-2), and the checks against them.

The toolchain can only be read from UnrealBuildTool's own log, so ``check_toolchain`` runs on each build's log
before anything is zipped; the engine build is read from ``Build.version`` and checked first.
"""
import json
import re
import sys
from pathlib import Path
from typing import NamedTuple

from shared.unreal.builds import BUILD_RE

from tools.unreal_plugin_builder.errors import BuildFailed, BuildRefused

SCHEMA = 1
SERIES_RE = re.compile(r"^\d{1,3}\.\d{1,3}\Z", re.ASCII)
ENGINE_BUILD_RE = re.compile(BUILD_RE, re.ASCII)
ENTRY_KEYS = frozenset({"engine_build", "toolchain", "uat_args", "debug_suffixes"})
TOP_KEYS = frozenset({"schema", "series"})
# UBT's line: "Using Visual Studio 14.44.35229 toolchain (<folder>/VC/Tools/MSVC/14.44.35207) and Windows
# 10.0.26100.0 SDK (<folder>)". Linux: "Using Clang compiler 20.1.8 (<engine>/.../v26_clang-20.1.8-rockylinux8/...)".
# A platform with no pattern here has no pin.
LOG_PATTERNS = {
    "Win64": (re.compile(r"Using Visual Studio (\S+) toolchain \(.*?[\\/]MSVC[\\/]([\d.]+)\) and Windows ([\d.]+) SDK"),
              ("visual_studio", "msvc_tools", "windows_sdk")),
    "Linux": (re.compile(r"Using Clang compiler ([\d.]+) \(.*?[\\/](v\d+_clang-[\d.]+-[^\\/]+)[\\/]"),
              ("clang", "clang_sdk")),
}
LOOSE_LOG_LINE = re.compile(r"\busing\b.*(visual studio|toolchain|compiler|clang|sdk)", re.IGNORECASE)
PLATFORMS = {"win32": "Win64", "linux": "Linux", "darwin": "Mac"}


class Pin(NamedTuple):
    engine_build: str
    toolchain: dict
    uat_args: tuple
    debug_suffixes: tuple


def host_platform(platform=None) -> str:
    """``Win64``, ``Linux`` or ``Mac`` for this machine (``sys.platform`` unless given)."""
    key = sys.platform if platform is None else platform
    if key not in PLATFORMS:
        raise BuildRefused(f"unsupported host platform {key!r}")
    return PLATFORMS[key]


def _entry(series, platform, entry):
    if not isinstance(entry, dict) or set(entry) != ENTRY_KEYS:
        raise BuildRefused(f"toolchains.json: UE {series} {platform} must have exactly {sorted(ENTRY_KEYS)}")
    if not ENGINE_BUILD_RE.match(str(entry["engine_build"])):
        raise BuildRefused(f"toolchains.json: UE {series} {platform} engine_build is not a build string")
    toolchain = entry["toolchain"]
    if not isinstance(toolchain, dict) or not toolchain or not all(
            isinstance(k, str) and isinstance(v, str) and v for k, v in toolchain.items()):
        raise BuildRefused(f"toolchains.json: UE {series} {platform} toolchain must map names to version strings")
    if platform not in LOG_PATTERNS:
        raise BuildRefused(f"toolchains.json: UE {series} {platform} has no toolchain log pattern")
    if set(toolchain) != set(LOG_PATTERNS[platform][1]):
        raise BuildRefused(f"toolchains.json: UE {series} {platform} toolchain keys must be "
                           f"{sorted(LOG_PATTERNS[platform][1])}")
    for key in ("uat_args", "debug_suffixes"):
        if not isinstance(entry[key], list) or not all(isinstance(v, str) for v in entry[key]):
            raise BuildRefused(f"toolchains.json: UE {series} {platform} {key} must be a list of strings")
    return Pin(entry["engine_build"], dict(toolchain), tuple(entry["uat_args"]), tuple(entry["debug_suffixes"]))


def load(path) -> dict:
    """``{(series, platform): Pin}``; refuses another schema, an unknown key and a series not ``MAJOR.MINOR``."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BuildRefused(f"cannot read {path}: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or set(data) != TOP_KEYS:
        raise BuildRefused(f"toolchains.json: schema must be {SCHEMA} with the keys {sorted(TOP_KEYS)}")
    if not isinstance(data["series"], dict):
        raise BuildRefused("toolchains.json: series must be an object")
    pins = {}
    for series, platforms in data["series"].items():
        if not SERIES_RE.match(series) or not isinstance(platforms, dict):
            raise BuildRefused(f"toolchains.json: series {series!r} is not MAJOR.MINOR")
        for platform, entry in platforms.items():
            pins[(series, platform)] = _entry(series, platform, entry)
    return pins


def pinned(pins, series, platform) -> Pin:
    if (series, platform) not in pins:
        raise BuildRefused(f"no pinned toolchain for UE {series} {platform}")
    return pins[(series, platform)]


def read_engine_build(engine_root) -> str:
    """``<engine>/Engine/Build/Build.version`` as ``MAJOR.MINOR.PATCH-CHANGELIST``."""
    path = Path(engine_root) / "Engine" / "Build" / "Build.version"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        build = f"{data['MajorVersion']}.{data['MinorVersion']}.{data['PatchVersion']}-{data['Changelist']}"
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise BuildRefused(f"cannot read the engine build from {path}: {type(exc).__name__}") from exc
    if not ENGINE_BUILD_RE.match(build):
        raise BuildRefused(f"{path} does not hold an engine build ({build!r})")
    return build


def check_engine(engine_root, series, pin) -> str:
    """The engine's build, refused unless its series is ``series`` and it is the pinned build."""
    if not (Path(engine_root) / "Engine" / "Build" / "InstalledBuild.txt").is_file():
        raise BuildRefused("the engine is not an installed build (no Engine/Build/InstalledBuild.txt): "
                           "a source-built engine makes UBT write into the engine's Intermediate and Programs")
    build = read_engine_build(engine_root)
    if ".".join(build.split("-")[0].split(".")[:2]) != series:
        raise BuildRefused(f"the engine is {build}, not a UE {series} build")
    if build != pin.engine_build:
        raise BuildRefused(f"the engine is {build}, the pinned build is {pin.engine_build}")
    return build


def check_toolchain(log_text, platform, pin) -> None:
    """The one toolchain line of a build's log must equal the pin (``BuildFailed`` otherwise)."""
    if platform not in LOG_PATTERNS:
        raise BuildRefused(f"no toolchain log check for {platform}")
    pattern, keys = LOG_PATTERNS[platform]
    lines = log_text.splitlines()
    found = {line.strip(): m.groups() for line in lines if (m := pattern.search(line))}  # distinct whole lines
    seen = [line.strip()[:300] for line in lines if LOOSE_LOG_LINE.search(line)][:10]
    if not found:
        raise BuildFailed(f"the build log has no toolchain line; toolchain lines found: {seen}")
    if len(found) > 1:
        raise BuildFailed(f"the build log has {len(found)} different toolchain lines: {sorted(found)}")
    got = dict(zip(keys, next(iter(found.values()))))
    for key in keys:
        if got[key] != pin.toolchain.get(key):
            raise BuildFailed(f"toolchain {key} is {got[key]}, pinned {pin.toolchain.get(key)}; "
                              f"toolchain lines found: {seen}")
