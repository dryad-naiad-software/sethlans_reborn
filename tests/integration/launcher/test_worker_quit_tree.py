# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Quit leaves nothing of the worker running (issue #250).

A stand-in worker (a real Python child using the worker's own stop watcher)
starts a grandchild in its own process group, as the worker starts Blender.
The launcher's real ``start_worker`` and quit cascade stop it.
"""

import subprocess
import textwrap
from pathlib import Path

import psutil
import pytest

from launcher import cascade, components

REPO = Path(__file__).resolve().parents[3]
TIMEOUT = 30  # only stops a broken run hanging

FAKE_WORKER = """
import os, signal, subprocess, sys, threading
sys.path[:0] = [{worker!r}, {repo!r}]
from sethlans_worker_agent import stop_watch

stopping = threading.Event()
group = ({{"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}} if os.name == "nt"
         else {{"start_new_session": True}})
blender = subprocess.Popen([sys.executable, "-c", "import threading; threading.Event().wait(120)"], **group)
if {obeys}:
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    stop_watch.start(stopping.set, stopping)
else:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
with open({pid_file!r} + ".part", "w") as handle:
    handle.write(str(blender.pid))
os.replace({pid_file!r} + ".part", {pid_file!r})
if stopping.wait(120):
    blender.kill()
    blender.wait()
    open({clean!r}, "w").close()
"""


def _wait_for(path: Path, proc) -> None:
    for _ in range(TIMEOUT * 20):
        if path.exists():
            return
        try:
            proc.wait(timeout=0.05)
        except subprocess.TimeoutExpired:  # still running
            continue
        break
    pytest.fail(f"the stand-in worker did not write {path.name}")


@pytest.mark.parametrize("obeys, grace", [(True, TIMEOUT), (False, 0.2)], ids=["graceful", "after-grace"])
def test_quit_stops_the_worker_and_the_process_under_it(mocker, tmp_path, obeys, grace):
    """#250: the worker runs its own shutdown when asked; one that does not is killed with its tree."""
    pid_file, clean = tmp_path / "blender.pid", tmp_path / "clean"
    script = tmp_path / "run_worker.py"
    script.write_text(textwrap.dedent(FAKE_WORKER).format(
        worker=str(REPO / "worker"), repo=str(REPO), obeys=obeys, pid_file=str(pid_file), clean=str(clean),
    ), encoding="utf-8")
    mocker.patch.object(components, "find_component_exe", return_value=script)
    mocker.patch.object(components, "is_frozen", return_value=False)
    mocker.patch.object(cascade, "WORKER_GRACE_SECONDS", grace)

    worker = components.start_worker(tmp_path / "logs" / "worker-start.log")
    started = []
    try:
        _wait_for(pid_file, worker)
        started = [psutil.Process(worker.pid)]
        blender = psutil.Process(int(pid_file.read_text()))
        started.append(blender)

        cascade.cascade_quit(worker, None, None)

        _, alive = psutil.wait_procs(started, timeout=TIMEOUT)
        assert alive == []
        assert clean.exists() is obeys
    finally:
        for proc in started or [worker]:
            try:
                proc.kill()
            except (psutil.NoSuchProcess, OSError):
                pass
