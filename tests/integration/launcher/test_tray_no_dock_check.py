# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``tools/check_tray_no_dock.py`` with the real tray (#368).

The check waits for lines the tray logs. Here the tray from source runs for real (Qt's
offscreen platform), and only macOS's answer is a stand-in, so a changed log line, state
file or variable fails here and not first in the installer build.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="PySide6 required for the tray")

REPO_ROOT = Path(__file__).resolve().parents[3]


def _load_tool():
    spec = importlib.util.spec_from_file_location("_check_tray_no_dock", REPO_ROOT / "tools" / "check_tray_no_dock.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.timeout(180)
def test_the_real_tray_reaches_both_points(tmp_path, monkeypatch, capfd):
    """#368: the tray says its menu is up, then follows the state file; both readings come
    after its lines, from one process, which is ended afterwards."""
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    tool = _load_tool()
    asked = set()

    def read(pid):
        asked.add(pid)
        return tool.MENU_BAR_ONLY, ""

    ended = []
    stop = tool.stop
    monkeypatch.setattr(tool, "stop", lambda proc: (stop(proc), ended.append((proc.pid, proc.poll()))))
    tool.check([sys.executable, str(REPO_ROOT / "shared" / "run_tray.py")], tmp_path, read)
    out = capfd.readouterr().out
    assert out.index(f"after {tool.MENU_UP!r}") < out.index(f"after {tool.LOOP_RUNS!r}")
    assert {pid for pid, _ in ended} == asked and ended[0][1] is not None
