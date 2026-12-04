# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Build the Blender add-on zip from ``blender_addon/sethlans`` (development).

The same build the manager serves at ``GET /api/blender-addon/``
(``shared.blender_addon_build``): the manifest, the add-on's ``*.py``
files and the repo ``LICENSE``, the version from the repo ``VERSION``
file, written as a deterministic zip.

Usage:
    python tools/build_blender_addon.py OUTPUT.zip [--version X.Y.Z]

Exit codes:
    0 = zip written
    1 = the build failed (missing source, bad version, link in the source)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from shared.blender_addon_build import AddonBuildError, build_addon_zip  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build the Sethlans Blender add-on zip.")
    parser.add_argument("output", type=Path, help="path of the zip to write")
    parser.add_argument("--version", help="version to stamp (default: the repo VERSION file)")
    args = parser.parse_args(argv)
    try:
        data = build_addon_zip(args.version)
    except AddonBuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    args.output.write_bytes(data)
    print(f"wrote {args.output} ({len(data)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
