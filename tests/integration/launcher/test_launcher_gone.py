# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Children stop when the launcher is killed (#610).

A stand-in launcher (a real Python process) starts two stand-in children that
run the real ``shared.launcher_watch``, each with a process below it, and is
killed hard. It is not reaped before the children are gone, so on POSIX they
watch a zombie.
"""

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import psutil

from tests._moved_file import wait_for_text

REPO = Path(__file__).resolve().parents[3]
TIMEOUT = 30  # only stops a broken run hanging

CHILD = """
import json, os, subprocess, sys, threading
sys.path.insert(0, {repo!r})
from shared import launcher_watch

role = sys.argv[1]
stop = threading.Event()
below = subprocess.Popen([sys.executable, "-c", "import threading; threading.Event().wait(120)"])
# "obeys" stops on request well inside its limit; "ignores" must be ended at the limit.
on_gone, limit = (stop.set, 60.0) if role == "obeys" else (lambda: None, 0.3)
launcher_watch.start(on_gone, limit, interval=0.05)
with open(role + ".part", "w") as handle:
    json.dump({{"pid": os.getpid(), "inherited": "SETHLANS_LAUNCHER_PID" in os.environ}}, handle)
os.replace(role + ".part", role + ".json")
if stop.wait(120):
    launcher_watch.finish()
    open(role + ".clean", "w").close()
"""

LAUNCHER = """
import os, subprocess, sys, threading
env = dict(os.environ, SETHLANS_LAUNCHER_PID=str(os.getpid()))
for role in ("obeys", "ignores"):
    subprocess.Popen([sys.executable, "child.py", role], env=env)
with open("launcher.part", "w") as handle:
    handle.write(str(os.getpid()))
os.replace("launcher.part", "launcher.pid")
threading.Event().wait(120)
"""


def test_children_end_when_the_launcher_is_killed(tmp_path):
    """#610: one stops the normal way, one is ended at its limit; nothing is left below either."""
    (tmp_path / "child.py").write_text(textwrap.dedent(CHILD).format(repo=str(REPO)), encoding="utf-8")
    (tmp_path / "launcher.py").write_text(textwrap.dedent(LAUNCHER), encoding="utf-8")
    stand_in = subprocess.Popen([sys.executable, "launcher.py"], cwd=tmp_path)
    started = []
    try:
        launcher = psutil.Process(int(wait_for_text(tmp_path / "launcher.pid", stand_in, TIMEOUT)))
        started.append(launcher)
        for role in ("obeys", "ignores"):
            info = json.loads(wait_for_text(tmp_path / f"{role}.json", stand_in, TIMEOUT))
            child = psutil.Process(info["pid"])
            below = child.children(recursive=True)
            assert info["inherited"] is False and below
            started += [child, *below]

        launcher.kill()

        _, alive = psutil.wait_procs(started[1:], timeout=TIMEOUT)
        assert alive == []
        assert (tmp_path / "obeys.clean").exists()
        assert not (tmp_path / "ignores.clean").exists()
    finally:
        for proc in [*started, stand_in]:
            try:
                proc.kill()
            except (psutil.NoSuchProcess, OSError):
                pass
        stand_in.wait(timeout=TIMEOUT)
