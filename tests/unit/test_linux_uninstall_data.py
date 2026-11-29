# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``packaging/linux/uninstall.sh [--remove-data [--user=<name>]]`` (FR-IN-5, AC-18).

The script-text check guards what a run cannot show (no sweep of every
home folder, no ``su``). Behaviour checks run ``main`` from a scratch install
folder with fake ``id``, ``runuser``, ``/proc`` and launcher
(``_linux_installer_harness``); it removes only that folder's own entries.
"""
from __future__ import annotations

import os
import re

import pytest

from shared.data_removal import FOREIGN
from tests.unit._linux_installer_harness import (
    COMMON_SH, LAUNCHER, MARKER, UNINSTALL_SH, Harness, removal_result, stat_table,
)

DATA = "/home/alice/.local/share/sethlans"


def test_no_sweep_of_every_home_and_no_su() -> None:
    """FR-IN-5 (owner decision 3a): only one account's data, never every /home/* folder; runuser, not su."""
    code = "\n".join(line for line in UNINSTALL_SH.read_text(encoding="utf-8").splitlines()
                     if not line.lstrip().startswith("#"))
    assert "/home/" not in code and "/root/" not in code
    assert not re.search(r"(^|[\s;&|(])su\s", code), "uninstall.sh still calls su"


@pytest.fixture
def harness(tmp_path) -> Harness:
    return Harness(tmp_path)


def test_data_is_kept_without_the_flag(harness) -> None:
    """FR-IN-5: data is kept unless asked; the program folder goes."""
    folder = harness.scratch_install()
    run = harness.uninstall(folder / "uninstall.sh")
    assert run.code == 0, run.stderr
    assert not run.calls("launcher") and not folder.exists()
    assert "User data preserved" in run.stdout


@pytest.mark.parametrize("sudo_user, args", [
    (None, ["--remove-data"]),                # whose data is unknown
    ("root", ["--remove-data"]),              # root only by name
    ("alice", ["--user=alice"]),              # --user without --remove-data
], ids=["no-account", "sudo-root", "user-without-flag"])
def test_refusals_remove_nothing(harness, sudo_user, args) -> None:
    """FR-IN-5 (owner decision 3a): refused before anything is stopped or removed."""
    folder = harness.scratch_install()
    harness.add_process(101, harness.canonical(folder) + "/" + LAUNCHER.as_posix())
    run = harness.uninstall(folder / "uninstall.sh", *args, sudo_user=sudo_user)
    assert run.code == 2
    assert (folder / LAUNCHER).exists() and not run.calls("kill") and not run.calls("launcher")


def test_folder_without_the_marker_is_refused(harness) -> None:
    """FR-IN-5 (security review): an uninstall.sh in a folder install.sh did not mark removes nothing."""
    folder = harness.scratch_install()
    (folder / MARKER).unlink()
    run = harness.uninstall(folder / "uninstall.sh")
    assert run.code == 1
    assert "is not a Sethlans install folder" in run.stderr
    assert (folder / LAUNCHER).exists() and (folder / "uninstall.sh").exists()


def test_folder_others_can_write_is_refused_before_sourcing(harness) -> None:
    """FR-IN-5 (owner decision 2026-11-29 a): a folder root does not own, or others can write, is refused
    before its common.sh is sourced, so nothing there runs and nothing is removed."""
    folder = harness.scratch_install()
    run = harness.uninstall(folder / "uninstall.sh",
                            STAT_TABLE=stat_table({harness.canonical(folder): "1000 755"}))
    assert run.code == 1
    assert "root owns and nobody else can write to" in run.stderr
    assert (folder / LAUNCHER).exists() and (folder / MARKER).exists()


def test_uninstall_carries_the_same_folder_check_as_common() -> None:
    """FR-IN-5: uninstall.sh's early_root_only_chain (run before sourcing common.sh) matches common.sh's
    root_only_chain."""
    def body(path, name) -> str:
        match = re.search(rf"^{name}\(\) \{{\n(.*?)^\}}", path.read_text(encoding="utf-8"), re.M | re.S)
        assert match, f"{path.name} has no {name}()"
        return match.group(1)
    assert body(UNINSTALL_SH, "early_root_only_chain") == body(COMMON_SH, "root_only_chain")


def test_stop_by_path_then_remove_data_as_the_user_then_files(harness) -> None:
    """FR-IN-5, AC-18: the launcher stops first, other Sethlans programs next, nothing else; then
    --remove-data as the user in a clean environment; then the files."""
    folder = harness.scratch_install()
    real = harness.canonical(folder)
    harness.add_process(101, f"{real}/bin/worker/run_worker")
    harness.add_process(102, f"{real}/{LAUNCHER.as_posix()}")
    harness.add_process(103, "/usr/bin/other-program")
    run = harness.uninstall(folder / "uninstall.sh", "--remove-data", STUB_RESULT=removal_result(0, [DATA]),
                            SETHLANS_SETTINGS_DIR="/elsewhere", SETHLANS_SETTINGS_FILE="/elsewhere/s.ini")
    assert run.code == 0, run.stderr
    assert run.calls("kill") == [["-TERM 102"], ["-TERM 101"]]
    order = run.order()
    assert order.index("kill") < order.index("launcher")
    assert ["-l", "alice", "-c"] in [call[:3] for call in run.calls("runuser")]
    assert run.calls("launcher")[0][:2] == ["--remove-data", "--remove-data-result"]
    assert "settings:unset:unset" in order
    assert (harness.root / "proc" / "103").exists()
    assert not folder.exists()
    assert "could not be removed" not in run.stderr


def test_foreign_files_stay_and_are_not_a_failure(harness) -> None:
    """AC-18: a foreign file in the install folder stays with the folder; foreign data kept by the launcher
    is normal, so no failure warning."""
    folder = harness.scratch_install()
    (folder / "notes.txt").write_text("mine\n", encoding="utf-8")
    result = removal_result(0, [f"{DATA}/worker"], [(f"{DATA}/notes.txt", FOREIGN)])
    run = harness.uninstall(folder / "uninstall.sh", "--remove-data", STUB_RESULT=result)
    assert run.code == 0, run.stderr
    assert sorted(os.listdir(folder)) == ["notes.txt"]
    assert "Kept" in run.stderr and "could not be removed" not in run.stderr


@pytest.mark.parametrize("code, result", [
    ("1", removal_result(1, [f"{DATA}/worker"], [(f"{DATA}/manager", "could not be removed: busy")])),
    ("2", ""),   # refused, no usable result
], ids=["partial", "no-result"])
def test_partial_removal_is_reported_not_fatal(harness, code, result) -> None:
    """FR-IN-5, AC-18: a partial or refused removal is reported; the uninstall still finishes."""
    folder = harness.scratch_install()
    run = harness.uninstall(folder / "uninstall.sh", "--remove-data", "--user=alice", sudo_user=None,
                            STUB_CODE=code, STUB_RESULT=result)
    assert run.code == 0, run.stderr
    assert f"launcher exit {code}" in run.stderr and "could not be removed" in run.stderr
    assert not folder.exists()
    if result:
        assert result in run.stderr


def test_symlinked_uninstaller_works_on_the_real_folder(harness) -> None:
    """FR-IN-5 (security review): run through a link, it uninstalls the folder it really lives in,
    not the link's folder."""
    folder = harness.scratch_install()
    elsewhere = harness.root / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep.txt").write_text("mine\n", encoding="utf-8")
    try:
        os.symlink(folder / "uninstall.sh", elsewhere / "uninstall.sh")
    except OSError as exc:
        pytest.skip(f"no symlink rights: {exc}")
    run = harness.uninstall(elsewhere / "uninstall.sh")
    assert run.code == 0, run.stderr
    assert not folder.exists()
    assert (elsewhere / "keep.txt").exists()
