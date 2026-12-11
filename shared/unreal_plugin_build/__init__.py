# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where the Unreal plugin's source, pins and prebuilt build zips sit, and the platforms it ships for (UP-PKG-1).

Standard library plus ``shared/`` only, no Django. Found like ``shared.blender_addon_build.addon_source_dir()``:
the bundle root when frozen, else the app dir (the repository root, or ``/app`` in Docker).
"""
from pathlib import Path

from shared.blender_addon_build import _bundle_root

# URL name, platform (the build's folder name), display name; the list's order.
PLATFORMS = (("windows", "Win64", "Windows"), ("linux", "Linux", "Linux"), ("macos", "Mac", "macOS"))


def unreal_plugin_dir() -> Path:
    return _bundle_root() / "unreal_plugin"


def plugin_source_dir() -> Path:
    """The plugin source folder: ``unreal_plugin/SethlansUnreal``."""
    return unreal_plugin_dir() / "SethlansUnreal"


def pins_file() -> Path:
    """The committed pins of the build zips: ``unreal_plugin/prebuilt-pins.json``."""
    return unreal_plugin_dir() / "prebuilt-pins.json"


def prebuilt_dir() -> Path:
    """Where fetched build zips sit: ``unreal_plugin/prebuilt`` (gitignored, empty in a source checkout)."""
    return unreal_plugin_dir() / "prebuilt"


def prebuilt_zip(series: str, platform: str) -> Path:
    """The fetched build zip of one series (``"5.8"``) and platform: ``prebuilt/ue<series>/<Platform>.zip``."""
    return prebuilt_dir() / f"ue{series}" / f"{platform}.zip"
