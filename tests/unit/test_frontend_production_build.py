# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The production build of the web app uses the production settings (#877)."""
import json
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "manager" / "frontend"


def test_the_production_build_uses_the_production_environment():
    """#877: without the replacement the built app silently refreshes as often as in development."""
    build = json.loads((FRONTEND / "angular.json").read_text(encoding="utf-8"))["projects"]["frontend"]["architect"]["build"]
    assert build["defaultConfiguration"] == "production"
    replaced = {entry["replace"]: entry["with"] for entry in build["configurations"]["production"].get("fileReplacements", [])}
    assert replaced == {"src/environments/environment.ts": "src/environments/environment.prod.ts"}
    texts = [(FRONTEND / name).read_text(encoding="utf-8") for pair in replaced.items() for name in pair]
    assert ["pollingIntervalMs: 10000" in text for text in texts] == [False, True]
