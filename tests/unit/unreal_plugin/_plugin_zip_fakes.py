# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fakes for the plugin assembly and download tests: a plugin source tree under a temporary bundle root, fake
build zips and the pins that name them. Not a test module."""
import hashlib
import io
import json
import shutil
import zipfile
from pathlib import Path

from shared import unreal_plugin_build
from shared.deterministic_zip import zip_bytes
from shared.unreal_plugin_build import cache, readiness
from shared.unreal_plugin_digest import source_digest

REPO = Path(__file__).resolve().parents[3]
UPLUGIN = {"FileVersion": 3, "Version": 1, "VersionName": "0.0.0", "FriendlyName": "Sethlans", "Installed": True,
           "Modules": []}
DEFAULT_BINARIES = {"a.dll": b"binary a", "b.pdb": b"binary b"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


class PluginWorld:
    """A bundle root holding a copy of the plugin source, an empty ``prebuilt/`` and a pins file."""

    def __init__(self, root):
        self.root = Path(root)
        self.plugin = self.root / "unreal_plugin" / "SethlansUnreal"
        shutil.copytree(REPO / "unreal_plugin" / "SethlansUnreal", self.plugin,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        self.digest = source_digest(self.plugin)
        self.pins = {}
        self.write_pins()

    def write_pins(self):
        text = json.dumps({"schema": 1, "builds": self.pins})
        (self.root / "unreal_plugin" / "prebuilt-pins.json").write_text(text, encoding="utf-8")

    def build_zip(self, platform="Win64", binaries=None, uplugin=None, digest=None, extra=None, files_extra=None):
        """Bytes of a fake build zip; ``extra`` adds entries, ``files_extra`` adds keys to ``files`` only."""
        binaries = DEFAULT_BINARIES if binaries is None else binaries
        members = {f"Binaries/{platform}/{name}": data for name, data in binaries.items()}
        files = {name: sha(data) for name, data in members.items()}
        files.update(files_extra or {})
        info = {"schema": 1, "plugin": "SethlansUnreal", "platform": platform, "source_digest": digest or self.digest,
                "git_commit": "c" * 40, "engine_series": "5.8", "files": files}
        members["build-info.json"] = json.dumps(info).encode()
        members["SethlansUnreal.uplugin"] = json.dumps(UPLUGIN if uplugin is None else uplugin).encode()
        members.update(extra or {})
        return zip_bytes(members)

    def add(self, series="5.8", platform="Win64", data=None, pin_digest=None, pin_sha=None, **kwargs):
        """Put a build zip in ``prebuilt/`` and pin it; returns the zip bytes."""
        data = self.build_zip(platform, **kwargs) if data is None else data
        path = unreal_plugin_build.prebuilt_zip(series, platform)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        self.pins.setdefault(series, {})[platform] = {
            "source_digest": pin_digest or self.digest, "zip_sha256": pin_sha or sha(data), "run_id": 1}
        self.write_pins()
        return data


def install(monkeypatch, tmp_path):
    """Point the package at a fresh :class:`PluginWorld` and a temporary cache folder."""
    world = PluginWorld(tmp_path / "bundle")
    monkeypatch.setattr(unreal_plugin_build, "_bundle_root", lambda: world.root)
    monkeypatch.setattr(cache, "cache_dir", lambda: tmp_path / "data" / "unreal-plugin")
    readiness.reset()
    cache.reset()
    return world


def symlink_entry(name, target):
    """A zip entry that is a symbolic link, as ``zipfile`` stores one."""
    info = zipfile.ZipInfo(name)
    info.create_system = 3
    info.external_attr = 0o120777 << 16
    return info, target.encode()


def zip_with_link(data, name, target="a.dll"):
    """``data`` (zip bytes) plus one symlink entry."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w") as dst:
        for zi in src.infolist():
            dst.writestr(zi, src.read(zi))
        info, payload = symlink_entry(name, target)
        dst.writestr(info, payload)
    return out.getvalue()
