# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fakes for the plugin build tool's tests: an engine folder, a toolchain log line and a fake build output. Not a
test module."""
import json
import shutil
from pathlib import Path

from tools.unreal_plugin_builder import toolchains

REPO = Path(__file__).resolve().parents[3]
PLUGIN_SRC = REPO / "unreal_plugin" / "SethlansUnreal"
ENGINE_BUILD = "5.8.4-58902052"
TOOLCHAIN_LINE = ("Using Visual Studio 14.44.35229 toolchain (C:\\VS\\VC\\Tools\\MSVC\\14.44.35207) and Windows "
                  "10.0.26100.0 SDK (C:\\Kits\\10).")
OTHER_MSVC_LINE = TOOLCHAIN_LINE.replace("14.44.35207", "14.43.34808")
COMMIT = "a" * 40
WIN = toolchains.pinned(toolchains.load(REPO / "unreal_plugin" / "toolchains.json"), "5.8", "Win64")


def fake_engine(root, build=ENGINE_BUILD):
    """``<root>/Engine/Build/Build.version`` for ``MAJOR.MINOR.PATCH-CHANGELIST``."""
    version, changelist = build.split("-")
    major, minor, patch = version.split(".")
    folder = Path(root) / "Engine" / "Build"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "InstalledBuild.txt").write_text("", encoding="utf-8")
    (folder / "Build.version").write_text(json.dumps(
        {"MajorVersion": int(major), "MinorVersion": int(minor), "PatchVersion": int(patch),
         "Changelist": int(changelist)}), encoding="utf-8")
    return Path(root)


def copy_plugin(dest):
    """A throwaway copy of the repository's plugin folder (a test may change it)."""
    shutil.copytree(PLUGIN_SRC, dest)
    return Path(dest)


def fake_output(out, dll=b"dll-bytes", pdb=b"pdb-bytes"):
    """What ``BuildPlugin`` leaves in ``out``: the packaged descriptor, binaries, a debug file and a host project."""
    out = Path(out)
    (out / "Binaries" / "Win64").mkdir(parents=True)
    (out / "Binaries" / "Win64" / "UnrealEditor-SethlansUnreal.dll").write_bytes(dll)
    (out / "Binaries" / "Win64" / "UnrealEditor-SethlansUnreal.pdb").write_bytes(pdb)
    (out / "Binaries" / "Win64" / "UnrealEditor.modules").write_text('{"Modules": []}', encoding="utf-8")
    (out / "Content" / "Python").mkdir(parents=True)
    (out / "Content" / "Python" / "init_unreal.py").write_text("pass\n", encoding="utf-8")
    (out / "HostProject").mkdir()
    (out / "HostProject" / "Host.uproject").write_text("{}", encoding="utf-8")
    (out / "SethlansUnreal.uplugin").write_text('{"Installed": true}', encoding="utf-8")
    return out
