# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Assemble the Sethlans Unreal plugin zip for one series and platform (development).

The same readiness check and assembly the manager uses for ``GET /api/unreal-plugin/<series>/<os>/``
(``shared.unreal_plugin_build``). Needs a fetched, pinned build zip under ``unreal_plugin/prebuilt/``.

Usage:
    python tools/build_unreal_plugin_zip.py --series 5.8 --platform Win64 --out FOLDER [--version X.Y.Z]

Exit codes:
    0 = zip written
    1 = not ready (the reason is printed) or the assembly failed
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from shared.unreal_plugin_build import PLATFORMS  # noqa: E402
from shared.unreal_plugin_build.assemble import build_plugin_zip  # noqa: E402
from shared.unreal_plugin_build.readiness import check, series_names  # noqa: E402
from shared.version import get_version  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build the Sethlans Unreal plugin zip.")
    parser.add_argument("--series", required=True, choices=series_names())
    parser.add_argument("--platform", required=True, choices=[platform for _, platform, _ in PLATFORMS])
    parser.add_argument("--out", required=True, type=Path, help="folder to write the zip into")
    parser.add_argument("--version", help="version to stamp (default: the repo VERSION file)")
    args = parser.parse_args(argv)
    version = args.version or get_version()
    ready = check(args.series, args.platform)
    if not ready.ready:
        print(f"Not ready: {ready.reason}", file=sys.stderr)
        return 1
    try:
        data = build_plugin_zip(args.series, args.platform, version, ready)
    except ValueError as exc:
        print(f"The assembly failed: {exc}", file=sys.stderr)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    target = args.out / f"SethlansUnreal-{version}-UE{args.series}-{args.platform}.zip"
    target.write_bytes(data)
    print(f"Wrote {target} ({len(data)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
