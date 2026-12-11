# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fetch the pinned Unreal plugin build zips from their GitHub Actions runs (UP-PKG-2).

    python tools/fetch_unreal_plugin_builds.py [--repo OWNER/NAME]
    python tools/fetch_unreal_plugin_builds.py --pin <run_id>

Fetch mode (no argument) downloads, for each series and platform pinned in ``unreal_plugin/prebuilt-pins.json`` for
the checked-out source, the pinned run's artifact into ``unreal_plugin/prebuilt/`` after the provenance, hash and
entry checks. A skipped or refused build is a WARNING (and a line in ``GITHUB_STEP_SUMMARY``), never a failure.
``--pin`` prints the pin entries of one run's artifacts as JSON. The token is ``GITHUB_TOKEN``, else ``GH_TOKEN``.
Exit 0, or 2 for a malformed pins file or wrong arguments. Standard library plus ``shared/``.
"""
import sys
from pathlib import Path

_REPO = str(Path(__file__).resolve().parents[1])
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)

from tools.unreal_plugin_fetch.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
