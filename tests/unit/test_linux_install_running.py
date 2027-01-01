# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``packaging/linux/install.sh`` over a running Sethlans (#924): it says what runs
and how to stop it, and exits before it changes anything.

The checks run the script's ``main`` under bash with a fake ``/proc``
(``_linux_installer_harness``), on Windows too. Only the last one looks at real
processes; it needs a real ``/proc`` and so runs on Linux alone.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.unit._linux_installer_harness import COMMON_SH, LAUNCHER, Harness

WORKER = "bin/worker/run_worker"


@pytest.fixture
def harness(tmp_path) -> Harness:
    return Harness(tmp_path)


def _files(folder: Path) -> dict:
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def _refused(run) -> None:
    assert run.code == 1, run.stderr
    assert "Sethlans is running from" in run.stderr and "Nothing was changed" in run.stderr
    assert not run.calls("kill") and "INSTALL" not in run.order()


def test_running_sethlans_stops_the_install_and_nothing_changes(harness) -> None:
    """#924: the real file step is in place, yet no file of the old version is touched, no link or desktop
    entry is made and nothing is stopped; the message names the programs, the account and the way to stop."""
    staging = harness.staging()
    prefix = harness.scratch_install()  # its path has a space
    (prefix / WORKER).parent.mkdir(parents=True)
    (prefix / WORKER).write_text("old version\n", encoding="utf-8")
    real = harness.canonical(prefix)
    harness.add_process(101, f"{real}/{WORKER}")
    harness.add_process(102, f"{real}/{LAUNCHER.as_posix()}")
    before = _files(prefix)
    run = harness.install(f"--prefix={harness.shown(prefix)}", real_files=True, cwd=staging)
    _refused(run)
    assert f"process 101, account alice: {real}/{WORKER}" in run.stderr
    assert "Quit Sethlans" in run.stderr and "handed back to the manager" in run.stderr
    assert "sudo kill -TERM 102\n" in run.stderr  # the launcher alone: it stops the rest
    assert _files(prefix) == before
    assert not (harness.root / "apps").exists() and not (harness.root / "symlink").exists()


def test_unattended_install_is_refused_before_setup(harness, tmp_path) -> None:
    """#924: with --setup-file too; the launcher never runs."""
    answers = tmp_path / "answers.ini"
    answers.write_text("[setup]\nmode = worker\n", encoding="utf-8")
    prefix = harness.scratch_install()
    harness.add_process(102, f"{harness.canonical(prefix)}/{LAUNCHER.as_posix()}")
    run = harness.install(f"--prefix={harness.shown(prefix)}", f"--setup-file={harness.shown(answers)}")
    _refused(run)
    assert not run.calls("launcher")


def test_programs_left_without_a_launcher_are_named_to_stop(harness) -> None:
    """#924: after a crash of the launcher, and with the program file already deleted."""
    prefix = harness.scratch_install()
    real = harness.canonical(prefix)
    harness.add_process(101, f"{real}/{WORKER} (deleted)")
    harness.add_process(103, f"{real}/bin/manager/run_manager")
    run = harness.install(f"--prefix={harness.shown(prefix)}")
    _refused(run)
    assert "sudo kill -TERM 101 103\n" in run.stderr


def test_other_programs_do_not_stop_the_install(harness) -> None:
    """#924: another prefix, a folder whose name only begins the same, the shell of the installer and a
    container's Sethlans (its own root folder) are not this Sethlans."""
    prefix = harness.scratch_install()
    real = harness.canonical(prefix)
    for pid, exe in enumerate((f"/srv/sethlans/{WORKER}", f"{real}-old/{WORKER}", f"{real}/bin-old/run_worker",
                               "/usr/bin/bash", f"{real}/{LAUNCHER.as_posix()}"), start=101):
        harness.add_process(pid, exe)
    (harness.root / "proc" / "105" / "root").mkdir()
    run = harness.install(f"--prefix={harness.shown(prefix)}")
    assert run.code == 0, run.stderr
    assert "INSTALL" in run.order() and "running" not in run.stderr


def test_container_running_the_files_of_this_folder_stops_the_install(harness) -> None:
    """#924: a container or sandbox with the folder mounted at the same path has its own root folder, but
    runs the same file."""
    prefix = harness.scratch_install()
    real = harness.canonical(prefix)
    program = prefix / WORKER
    program.parent.mkdir(parents=True)
    program.write_text(f"{real}/{WORKER}", encoding="utf-8")  # the fake readlink prints the file
    entry = harness.root / "proc" / "105"
    (entry / "root").mkdir(parents=True)
    os.link(program, entry / "exe")
    run = harness.install(f"--prefix={harness.shown(prefix)}")
    _refused(run)
    assert "sudo kill -TERM 105\n" in run.stderr


def test_prefix_given_through_a_link_is_recognised(harness) -> None:
    """#924: /proc names the real folder, the admin may name a link to it."""
    prefix = harness.scratch_install()
    link = harness.root / "link"
    try:
        link.symlink_to(prefix, target_is_directory=True)
    except OSError:
        pytest.skip("no right to make symbolic links")
    harness.add_process(102, f"{harness.canonical(prefix)}/{LAUNCHER.as_posix()}")
    _refused(harness.install(f"--prefix={harness.shown(link.parent)}/link"))


def test_unreadable_proc_warns_and_installs(harness) -> None:
    """#924: where nothing can be looked up, a refusal would block every install, so it only warns."""
    shutil.rmtree(harness.root / "proc")
    run = harness.install()
    assert run.code == 0, run.stderr
    assert "[WARNING] Could not check whether Sethlans is running" in run.stderr and "INSTALL" in run.order()


@pytest.mark.skipif(not os.path.exists("/proc/self/exe"), reason="needs a real /proc (Linux)")
def test_a_real_process_is_found_by_its_program_file(tmp_path) -> None:
    """#924: the real /proc: a program started from the folder is found, also once its file is deleted,
    and not for the folder next to it."""
    folder = tmp_path / "opt dir" / "bin"
    folder.mkdir(parents=True)
    program = folder / "run_worker"
    shutil.copy(os.path.realpath(shutil.which("bash")), program)

    def found(where: Path) -> list:
        out = subprocess.run(["bash", "-c", 'source "$1"; pids_running_from "$2"', "x", str(COMMON_SH), str(where)],
                             capture_output=True, text=True, timeout=30, check=True)
        return out.stdout.split()

    # bash's own "read" waits for the pipe, so the program runs until it is closed.
    with subprocess.Popen([str(program), "-c", "read -r line"], stdin=subprocess.PIPE) as proc:
        try:
            real = Path(os.path.realpath(folder))
            assert found(real) == [str(proc.pid)]
            assert found(real.parent / "bi") == []
            program.unlink()
            assert found(real) == [str(proc.pid)]
        finally:
            proc.kill()
