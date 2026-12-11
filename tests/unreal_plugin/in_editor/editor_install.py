# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the runner installs: the shipped plugin zip, assembled from a build zip exactly as the manager does, and
extracted into the throwaway project's ``Plugins/`` folder (project-level only; never into an engine)."""
import io
import os
import zipfile
from pathlib import Path

from shared.unreal_plugin_build import assemble
from shared.unreal_plugin_build.entries import BadBuild, check_build_zip
from shared.unreal_plugin_build.readiness import Readiness

from tools.unreal_plugin_builder.errors import BuildRefused

STALE_TEXT = "the build zip is for another plugin source: rebuild the plugin binaries: tools/build_unreal_plugin.py"
PLUGIN_VERSION = "0.0.0"  # the tests run the shipped code, not a release


def read_build_zip(path, platform, digest) -> tuple:
    """``(bytes, build-info)`` of a build zip that passes the entry rules for ``platform`` and was built from the
    checked-out source (``digest``); ``BuildRefused`` otherwise."""
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        raise BuildRefused(f"cannot read the build zip {path}: {exc}") from exc
    try:
        info = check_build_zip(data, platform)
    except BadBuild as exc:
        raise BuildRefused(f"the build zip {path} is not a plugin build for {platform}: {exc}") from exc
    if info["source_digest"] != digest:
        raise BuildRefused(STALE_TEXT)
    return data, info


def plugin_zip(data, info, platform) -> bytes:
    """The zip the manager would serve for this build (``assemble.build_plugin_zip``, version ``0.0.0``)."""
    return assemble.build_plugin_zip(info["engine_series"], platform, PLUGIN_VERSION, Readiness(True, None, data, info))


def extract(zip_bytes, project_dir) -> Path:
    """Extract into ``<project>/Plugins/`` (the zip's names start with ``SethlansUnreal/``); returns that folder."""
    plugins = Path(project_dir) / "Plugins"
    root = os.path.realpath(plugins)
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
        for name in archive.namelist():
            target = os.path.realpath(os.path.join(root, name))
            if os.path.commonpath([root, target]) != root or not name.startswith(assemble.ROOT):
                raise BuildRefused(f"the plugin zip has an entry outside Plugins/{assemble.ROOT}: {name!r}")
        archive.extractall(root)
    return plugins / "SethlansUnreal"
