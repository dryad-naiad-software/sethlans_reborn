# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A new start is clean after a launcher that crashed (#610).

Real stand-in processes are written into a real record in a scratch settings
folder, then the real launcher runs on it: its lock, record, tray start, loop
and data removal. Only its first loop state, and what reaches outside the
test (signals, the IPC thread, logging setup, the login entry), is replaced.
"""
from __future__ import annotations

import subprocess
import sys

import psutil
import pytest

from launcher import (children_record, components, leftovers, machine_loop, record_file, record_identity, remove_data,
                      run_launcher, setup_state, supervision)
from launcher.health_probe import QuitRequested
from tests.unit._off_system_tmp import off_system_tmp_path_fixture

# macOS temp folders are under /private/var, a system folder that data removal refuses.
tmp_path = off_system_tmp_path_fixture()

TIMEOUT = 30  # only stops a broken run hanging
WAITS = "import threading; threading.Event().wait(120)"
# Each stand-in says it is up before it is recorded: until then the system may not yet report its
# final program (a macOS framework Python starts itself again).
READY = "print(0, flush=True); " + WAITS
WITH_A_CHILD = f"""
import os, subprocess, sys, threading
below = subprocess.Popen([sys.executable, "-c", {WAITS!r}])
print(below.pid, os.getpid(), flush=True)
threading.Event().wait(120)
"""


@pytest.fixture
def stand_ins():
    """Start stand-ins; everything started, and everything below it, is killed at the end."""
    started, popens = [], []

    def _start(code):
        proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        popens.append(proc)
        process = psutil.Process(proc.pid)
        started.append(process)
        said = [int(word) for word in proc.stdout.readline().split()]
        if code == READY:
            started.extend(process.children(recursive=True))
            return process, None, None
        below, itself = psutil.Process(said[0]), psutil.Process(said[1])
        started.extend([below, itself, *below.children(recursive=True)])
        return process, below, itself

    yield _start
    for process in started:
        try:
            process.kill()
        except psutil.NoSuchProcess:
            pass
    for proc in popens:
        proc.wait(timeout=TIMEOUT)
        proc.stdout.close()


@pytest.fixture
def settings_dir(monkeypatch, tmp_path):
    folder = tmp_path / "settings"
    monkeypatch.setenv("SETHLANS_SETTINGS_DIR", str(folder))
    monkeypatch.setenv("SETHLANS_SETTINGS_FILE", str(folder / "sethlans.ini"))
    monkeypatch.setenv("SETHLANS_MANAGER_DATA_DIR", str(tmp_path / "manager-data"))
    monkeypatch.setattr(leftovers, "LIMITS", leftovers.Limits(wait=0.3, killed=TIMEOUT, launcher=0.3, poll=0.05))
    supervision._reset_quit_requested_for_tests()
    yield folder
    supervision._reset_for_tests()
    children_record._record = None


@pytest.fixture
def launcher(mocker, tmp_path, settings_dir):
    """The real launcher with a stand-in tray; ``launcher.step`` stands for its first loop state."""
    tray = tmp_path / "tray.py"
    tray.write_text(WAITS, encoding="utf-8")
    mocker.patch.object(components, "find_component_exe", return_value=tray)
    mocker.patch.object(run_launcher, "TRAY_START_CHECK_SECONDS", 0.1)
    mocker.patch.object(run_launcher.browser_launch, "is_headless", return_value=False)
    mocker.patch.object(run_launcher.supervision, "install_signal_handlers")
    mocker.patch.object(run_launcher.supervision, "start_ipc_poll_thread")
    mocker.patch.object(run_launcher.diagnostics, "install_diagnostics")
    mocker.patch("launcher.logging_setup.configure")
    return mocker.patch.object(machine_loop, "_step", side_effect=QuitRequested)


def _record(launcher_process=None, **children):
    entries = [record_identity.describe(role, process.pid) for role, process in children.items()]
    head = None if launcher_process is None else record_identity.describe("launcher", launcher_process.pid)
    record_file.write(setup_state.setup_dir().parent, head, entries)


def _ended(*processes) -> bool:
    return not psutil.wait_procs(processes, timeout=TIMEOUT)[1]


def test_a_new_start_ends_what_is_left_and_only_then_goes_on(launcher, stand_ins, settings_dir):
    """#610: the old worker goes with its child, the old tray alone; the new tray is untouched."""
    worker, blender, _ = stand_ins(WITH_A_CHILD)
    old_tray, opened, tray_python = stand_ins(WITH_A_CHILD)  # in a Windows venv not the recorded process
    _record(worker=worker, tray=old_tray)
    seen = {}

    def _first_state(ctx, decision, setup):
        seen["old ended"] = _ended(worker, blender, old_tray, tray_python)
        seen["new tray runs"] = ctx.tray.poll() is None
        seen["recorded"] = [(e.role, e.pid) for e in record_file.read(settings_dir, pytest.fail).children]
        seen["tray"] = ctx.tray.pid
        seen["next start"] = [record_identity.look(e) for e in record_file.read(settings_dir, pytest.fail).children]
        raise QuitRequested()

    launcher.side_effect = _first_state

    assert run_launcher._main(["--no-browser"]) == 0

    assert seen["old ended"] and seen["new tray runs"]
    assert seen["recorded"] == [("tray", seen["tray"])]
    assert seen["next start"] == [record_identity.OURS]  # what the launcher wrote is found again
    assert opened.is_running() and opened.status() != psutil.STATUS_ZOMBIE
    assert record_file.read(settings_dir, pytest.fail) == record_file.Reading()  # an orderly end


def test_with_the_lock_free_but_the_recorded_launcher_alive_nothing_is_stopped(launcher, stand_ins,
                                                                               settings_dir, capsys):
    """#610: a deleted lock file or a copied folder: the second start refuses."""
    old_launcher = stand_ins(READY)[0]
    worker = stand_ins(READY)[0]
    _record(old_launcher, worker=worker)
    before = record_file.record_path(settings_dir).read_bytes()

    assert run_launcher._main(["--no-browser"]) == 0

    assert "already running" in capsys.readouterr().err
    assert old_launcher.is_running() and worker.is_running()
    assert record_file.record_path(settings_dir).read_bytes() == before
    launcher.assert_not_called()


def test_data_removal_removes_nothing_until_everything_is_ended(mocker, stand_ins, settings_dir, capsys):
    """#610: first something cannot be ended, then it can; setup/ goes with the record in it."""
    mocker.patch.object(remove_data, "remove_login_entry", side_effect=lambda result: result)
    manager = stand_ins(READY)[0]
    _record(manager=manager)
    setup_state.write_launcher_state("RUNNING")
    real_kill = leftovers._kill_checked
    kill = mocker.patch.object(leftovers, "_kill_checked", return_value=[])
    mocker.patch.object(leftovers, "LIMITS", leftovers.Limits(wait=0.1, killed=0.1, launcher=0.1, poll=0.05))

    assert remove_data.run() == remove_data.EXIT_REFUSED

    assert "the manager" in capsys.readouterr().out and manager.is_running()
    assert record_file.record_path(settings_dir).exists()
    kill.side_effect = real_kill
    mocker.patch.object(leftovers, "LIMITS", leftovers.Limits(wait=0.1, killed=TIMEOUT, launcher=0.1, poll=0.05))

    assert remove_data.run() == remove_data.EXIT_DONE

    assert _ended(manager) and not (settings_dir / "setup").exists()
