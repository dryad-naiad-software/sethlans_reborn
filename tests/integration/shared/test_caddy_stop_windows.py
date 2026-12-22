# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A real Caddy ends on the supervisor's stop request on Windows (issue #358).

The behaviour is Windows' own (consoles and Ctrl+Break), so this is skipped
elsewhere, and where the checkout has no Caddy in ``.venv-build/caddy/``.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from shared.frozen_paths import get_caddy_path

REPO_ROOT = Path(__file__).resolve().parents[3]
PARENT = Path(__file__).with_name("_caddy_stop_parent.py")
WELL_INSIDE_THE_GRACE_S = 2.5  # the grace is 5 s; the stop itself takes milliseconds


@pytest.mark.skipif(sys.platform != "win32", reason="Windows consoles and Ctrl+Break")
@pytest.mark.parametrize("console", ["yes", "no"])
def test_caddy_ends_on_the_stop_request(tmp_path, console):
    """#358: Caddy ends by itself, fast, from a supervisor with or without a console; nobody else is hit."""
    caddy = Path(get_caddy_path())
    if not caddy.is_file():
        pytest.skip(f"Caddy binary not found at {caddy}")
    result = tmp_path / "result.json"
    # The base interpreter: a virtual environment's python.exe starts a second process.
    parent = subprocess.run(
        [sys._base_executable, str(PARENT), str(REPO_ROOT), str(caddy), str(result), console],
        creationflags=subprocess.CREATE_NO_WINDOW if console == "yes" else subprocess.DETACHED_PROCESS,
        env={**os.environ, "APPDATA": str(tmp_path), "LOCALAPPDATA": str(tmp_path)},
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)

    assert parent.returncode == 0  # the supervisor's process did not get the event
    found = json.loads(result.read_text(encoding="utf-8"))
    assert "error" not in found, found["error"]
    assert found["has_console"] is (console == "yes")
    assert [stop["exit_code"] for stop in found["stops"]] == [0, 0], found  # a kill gives 1
    assert max(stop["seconds"] for stop in found["stops"]) < WELL_INSIDE_THE_GRACE_S, found
    assert found["bystander"] == 0
