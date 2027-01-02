# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``packaging/linux/uninstall.sh`` on a terminal (#953): it asks whether to keep or remove the data before
anything is stopped or removed, has no default, and names the folders of what stays. Runs through the
fakes of ``_linux_installer_harness``; the account's login shell sees this test's ``XDG_DATA_HOME``.
"""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from launcher.remove_data import RUNNING, _refused
from tests.unit._linux_installer_harness import LAUNCHER, Harness, removal_result

QUESTION = "What should happen to the projects, renders, settings and database of alice?"


@pytest.fixture
def harness(tmp_path) -> Harness:
    return Harness(tmp_path)


@pytest.fixture
def folder(harness):
    """An installed Sethlans with a running launcher."""
    folder = harness.scratch_install()
    harness.add_process(101, harness.canonical(folder) + "/" + LAUNCHER.as_posix())
    return folder


@pytest.fixture
def data(harness) -> dict:
    """The environment of an account with data, its data folder somewhere else."""
    settings = harness.root / "share" / "sethlans"
    settings.mkdir(parents=True)
    (settings / "sethlans.ini").write_text(
        "[setup]\ndata_dir = /wrong\n[paths]\n# data_dir = /old\ndata_dir = /big disk/farm\n[server]\nport = 8080\n",
        encoding="utf-8")
    return {"XDG_DATA_HOME": harness.shown(harness.root / "share")}


def _untouched(run, folder) -> bool:
    return (folder / LAUNCHER).exists() and not run.calls("kill") and not run.calls("launcher")


def test_keep_removes_only_the_program_and_names_the_folders(harness, folder, data) -> None:
    """#953: asked first, with both folders; afterwards what was kept is named with them again."""
    run = harness.uninstall(folder / "uninstall.sh", answers="keep\n", **data)
    assert run.code == 0, run.stderr
    assert QUESTION in run.stderr
    for text in (run.stderr, run.stdout.split("Kept:")[1]):
        assert f"  {data['XDG_DATA_HOME']}/sethlans\n  /big disk/farm\n" in text
    assert "/wrong" not in run.stderr and "/old" not in run.stderr
    assert not folder.exists() and not run.calls("launcher")


def test_remove_needs_the_whole_word(harness, folder, data) -> None:
    """#953: Enter, y or a part of the word is no answer; the word remove runs the data removal."""
    run = harness.uninstall(folder / "uninstall.sh", answers="\ny\nrem\nremove\n",
                            STUB_RESULT=removal_result(0, ["/big disk/farm/manager"]), **data)
    assert run.code == 0, run.stderr
    assert run.stderr.count("Type keep or remove: ") == 4
    assert run.calls("launcher")[0][0] == "--remove-data"
    assert "Data removal for alice finished" in run.stdout and "Kept:" not in run.stdout
    assert not folder.exists()


@pytest.mark.parametrize("answers", ["", "\n", "remove"], ids=["end", "enter-end", "word-without-enter"])
def test_no_answer_changes_nothing(harness, folder, data, answers) -> None:
    """#953: the end of the input is no answer; nothing is stopped or removed."""
    run = harness.uninstall(folder / "uninstall.sh", answers=answers, **data)
    assert run.code == 1
    assert "Nothing was stopped or removed" in run.stderr
    assert _untouched(run, folder)


@pytest.mark.parametrize("flag, removals", [("--keep-data", 0), ("--remove-data", 1)])
def test_a_flag_answers_beforehand(harness, folder, data, flag, removals) -> None:
    """#953: with either flag nothing is asked, on a terminal too."""
    run = harness.uninstall(folder / "uninstall.sh", flag, answers="", STUB_RESULT=removal_result(0), **data)
    assert run.code == 0, run.stderr
    assert "Type" not in run.stderr and len(run.calls("launcher")) == removals
    assert not folder.exists()


def test_both_flags_are_refused(harness, folder) -> None:
    """#953: keep and remove together is a mistake, not a choice."""
    run = harness.uninstall(folder / "uninstall.sh", "--remove-data", "--keep-data")
    assert run.code == 2 and _untouched(run, folder)


@pytest.mark.parametrize("sudo_user, said", [(None, "No account is named"), ("alice", "No Sethlans data was found for alice")])
def test_nothing_found_is_said_before_the_program_goes(harness, folder, sudo_user, said) -> None:
    """#953: no account or the wrong one: --user is named while it can still be used; removal is not offered."""
    empty = {"XDG_DATA_HOME": harness.shown(harness.root / "none")}
    run = harness.uninstall(folder / "uninstall.sh", answers="remove\n", sudo_user=sudo_user, **empty)
    assert run.code == 1 and _untouched(run, folder)
    assert said in run.stderr and "--user=<name>" in run.stderr and QUESTION not in run.stderr
    run = harness.uninstall(folder / "uninstall.sh", answers="continue\n", sudo_user=sudo_user, **empty)
    assert run.code == 0, run.stderr
    assert said in run.stdout and not run.calls("launcher") and not folder.exists()


def test_remove_data_for_an_account_without_data(harness, folder) -> None:
    """#953: on a terminal it stops with the program still there; without one it goes on as before, but does
    not say the removal finished."""
    empty = {"XDG_DATA_HOME": harness.shown(harness.root / "none"), "STUB_RESULT": removal_result(0)}
    run = harness.uninstall(folder / "uninstall.sh", "--remove-data", answers="", **empty)
    assert run.code == 2 and "--user=<name>" in run.stderr and _untouched(run, folder)
    run = harness.uninstall(folder / "uninstall.sh", "--remove-data", **empty)
    assert run.code == 0, run.stderr
    assert "No Sethlans data was found for alice" in run.stdout and "finished" not in run.stdout
    assert not folder.exists()


def test_a_refused_removal_keeps_the_program_on_a_terminal(harness, folder, data) -> None:
    """#953: Sethlans still runs: the program stays, to try again. Without a terminal the uninstall goes on."""
    code, payload = _refused(RUNNING)
    stub = {"STUB_CODE": str(code), "STUB_RESULT": str(payload)}
    run = harness.uninstall(folder / "uninstall.sh", answers="remove\n", **stub, **data)
    assert run.code == 1 and "the program stays installed" in run.stderr
    assert (folder / LAUNCHER).exists() and (folder / "uninstall.sh").exists()
    run = harness.uninstall(folder / "uninstall.sh", "--remove-data", **stub, **data)
    assert run.code == 0 and not folder.exists()
    assert "  /big disk/farm\n" in run.stderr


@pytest.mark.parametrize("broken", ["launcher", "result-folder"])
def test_a_removal_that_never_ran_keeps_the_program_on_a_terminal(harness, folder, data, broken) -> None:
    """#953: a login shell that does not work, or no result folder: nothing was removed, so the program stays."""
    if broken == "result-folder":
        (harness.root / "tmp").rmdir()
    run = harness.uninstall(folder / "uninstall.sh", answers="remove\n", STUB_CODE="1", **data)
    assert run.code == 1 and "the program stays installed" in run.stderr
    assert (folder / LAUNCHER).exists() and (folder / "uninstall.sh").exists()


@pytest.mark.parametrize("profile", [
    'printf "welcome, no line end";',
    'PATH=/usr/bin:/bin sleep 6 &',     # holds the output open for longer than the lookup may take
], ids=["text", "background-program"])
def test_a_login_profile_does_not_hide_the_folders(harness, folder, data, profile) -> None:
    """#953: text without a line end, or a program left in the background, and the folders are still found."""
    harness.add_login_profile(profile)
    run = harness.uninstall(folder / "uninstall.sh", answers="", TEST_LOOKUP_SECONDS="4", **data)
    assert f"  {data['XDG_DATA_HOME']}/sethlans\n  /big disk/farm\n" in run.stderr


def test_a_login_profile_that_hangs_does_not_hang_the_uninstall(harness, folder, data) -> None:
    """#953: the lookup ends after its time; the question comes with the usual place."""
    harness.add_login_profile("PATH=/usr/bin:/bin sleep 4;")
    run = harness.uninstall(folder / "uninstall.sh", answers="", TEST_LOOKUP_SECONDS="1", **data)
    assert QUESTION in run.stderr and "could not be looked up" in run.stderr


def test_control_characters_in_a_path_are_not_printed(harness, folder, data) -> None:
    """#953: the account's own settings file cannot send escape sequences to the admin's terminal."""
    ini = harness.root / "share" / "sethlans" / "sethlans.ini"
    ini.write_bytes("[paths]\ndata_dir = /a\x1b[2J\x9bb/jos\u00e9\r\n".encode())
    run = harness.uninstall(folder / "uninstall.sh", "--keep-data", **data)
    assert run.code == 0, run.stderr
    assert "  /a?[2J?b/jos\u00e9" in run.stdout
    assert "\x1b" not in run.stdout and "\x9b" not in run.stdout


@pytest.mark.skipif(sys.platform != "linux", reason="needs a pseudo-terminal and the Linux tools")
def test_a_real_terminal_is_asked(harness, folder, data) -> None:
    """#953: the terminal check itself: with a pseudo-terminal as input and stderr the question comes."""
    import pty  # not on Windows
    master, slave = pty.openpty()
    try:
        os.write(master, b"keep\n")
        driver = 'source "$1"; TARGET_USER=alice; on_terminal && ask_about_data && echo "got $ANSWER"'
        proc = subprocess.run([harness.bash, "-c", driver, "driver", harness.shown(folder / "uninstall.sh")],
                              env=harness._env("alice", {}), stdin=slave, stderr=slave,
                              stdout=subprocess.PIPE, timeout=30)
        seen = os.read(master, 65536).decode()
    finally:
        os.close(slave)
        os.close(master)
    assert proc.returncode == 0 and proc.stdout == b"got keep\n", seen
    assert "Type keep or remove" in seen
