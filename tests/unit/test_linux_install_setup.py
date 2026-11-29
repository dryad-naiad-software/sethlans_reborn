# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``packaging/linux/install.sh --setup-file=<path> [--user=<name>]`` (FR-IN-3, AC-11).

The script-text check guards what a run cannot show (the old switches and
the ``su`` calls are gone). Behaviour checks run the script's ``main`` under
bash with fake ``id``, ``runuser`` and launcher (``_linux_installer_harness``);
they need no root and touch no system folder.
"""
from __future__ import annotations

import re

import pytest

from tests.unit._linux_installer_harness import (
    INSTALL_SH, LAUNCHER, MARKER, Harness, failed_setup_result, invalid_result, saved_result, stat_table,
)


def _code(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def test_old_first_run_steps_are_gone() -> None:
    """FR-IN-3: the old switches, first-run writes and su calls are removed; setup is the launcher's job."""
    code = _code(INSTALL_SH.read_text(encoding="utf-8"))
    left = [gone for gone in ("topology", ".setup_complete", "--enroll-and-exit", "SETHLANS_ENROLLMENT_KEY",
                              "--unattended", "--manager-host", "--enrollment-key-file") if gone in code]
    assert not left, f"install.sh still has {left}"
    assert not re.search(r"(^|[\s;&|(])su\s", code), "install.sh still calls su"


@pytest.fixture
def harness(tmp_path) -> Harness:
    return Harness(tmp_path)


@pytest.fixture
def answers(tmp_path):
    path = tmp_path / "my answers" / "worker setup.ini"
    path.parent.mkdir()
    path.write_text("[setup]\nmode = worker\n", encoding="utf-8")
    return path


def _prefix(harness: Harness):
    prefix = harness.root / "opt dir" / "sethlans"
    harness.add_launcher(prefix)
    (prefix / MARKER).write_text("x\n", encoding="utf-8")
    return prefix


@pytest.mark.parametrize("prefix, code, says", [
    ("/", 1, "a system folder"),
    ("/opt", 1, "a system folder"),
    ("/./etc", 1, "Cannot install to /etc: a system folder"),   # canonicalised first
    ("/usr/local/", 1, "Cannot install to /usr/local: a system folder"),
    ("/opt/seth\tlans", 2, "outside printable ASCII"),
], ids=["root", "opt", "dot-etc", "usr-local", "control-char"])
def test_system_and_unprintable_prefixes_are_refused(harness, prefix, code, says) -> None:
    """FR-IN-3 (security review): never / or a system folder, nor a path a command line would mangle."""
    run = harness.install(f"--prefix={prefix}")
    assert run.code == code, run.stderr
    assert says in run.stderr
    assert "INSTALL" not in run.order()


def test_foreign_folder_is_refused(harness) -> None:
    """FR-IN-3 (security review): an existing folder with other files and no install marker is not ours."""
    folder = harness.root / "busy"
    folder.mkdir()
    (folder / "notes.txt").write_text("mine\n", encoding="utf-8")
    run = harness.install(f"--prefix={harness.shown(folder)}")
    assert run.code == 1, run.stderr
    assert "is not a Sethlans install folder" in run.stderr and "INSTALL" not in run.order()


@pytest.mark.parametrize("owner", ["1000 755", "0 775"], ids=["user-owned-parent", "group-writable-parent"])
def test_prefix_not_under_root_only_folders_is_refused(harness, owner) -> None:
    """FR-IN-3 (owner decision 2026-11-29 a): standard folders only; the prefix's nearest existing
    folder and every parent must be root's and writable by nobody else."""
    parent = harness.root / "parent"
    parent.mkdir()
    run = harness.install(f"--prefix={harness.shown(parent / 'sethlans')}",
                          STAT_TABLE=stat_table({harness.canonical(parent): owner}))
    assert run.code == 1, run.stderr
    assert "root owns and nobody else can write to" in run.stderr and "INSTALL" not in run.order()


def test_default_prefix_is_accepted(harness) -> None:
    """FR-IN-3 (owner decision 2026-11-29 a): the default /opt/sethlans under root-only folders installs."""
    run = harness.install()
    assert run.code == 0, run.stderr
    assert "INSTALL" in run.order() and "installed successfully to /opt/sethlans" in run.stdout


def test_reinstall_replaces_bin_and_writes_the_marker(harness) -> None:
    """FR-IN-3 (gatekeeper): a second install replaces bin/ (no bin/bin) and marks the folder."""
    staging = harness.staging()
    prefix = harness.root / "opt" / "sethlans"
    for _ in range(2):
        run = harness.install(f"--prefix={harness.shown(prefix)}", real_files=True, cwd=staging)
        assert run.code == 0, run.stderr
    assert (prefix / MARKER).is_file() and (prefix / LAUNCHER).is_file() and (prefix / "common.sh").is_file()
    assert not (prefix / "bin" / "bin").exists()


def test_missing_applications_folder_is_created(harness) -> None:
    """#384: with no applications folder (a minimal system), the install makes it and places the
    desktop entry instead of stopping half-way after bin/."""
    staging = harness.staging()
    apps = harness.root / "apps"
    assert not apps.exists()
    run = harness.install(f"--prefix={harness.shown(harness.root / 'opt' / 'sethlans')}", real_files=True, cwd=staging)
    assert run.code == 0, run.stderr
    assert (apps / "sethlans.desktop").is_file()
    assert "installed successfully" in run.stdout


@pytest.mark.parametrize("sudo_user, user_arg", [
    (None, None),          # no sudo account and no --user
    ("root", None),        # sudo from a root shell
    ("alice", "toor"),     # another uid-0 name is still root
    ("alice", "nobody2"),  # no such account
], ids=["no-account", "sudo-root", "uid0-alias", "unknown"])
def test_refusals_install_nothing(harness, answers, sudo_user, user_arg) -> None:
    """FR-IN-3: root only as --user=root, an account is needed; refused before anything is installed."""
    args = [f"--setup-file={harness.shown(answers)}"] + ([f"--user={user_arg}"] if user_arg else [])
    run = harness.install(*args, sudo_user=sudo_user)
    assert run.code == 2, run.stderr
    assert "INSTALL" not in run.order() and not run.calls("runuser")


def test_unreadable_answers_file_installs_nothing(harness, tmp_path) -> None:
    """FR-IN-3: the readable check runs as the user and comes first."""
    run = harness.install(f"--setup-file={harness.shown(tmp_path / 'missing.ini')}")
    assert run.code == 2
    assert run.calls("runuser")[0][:4] == ["-u", "alice", "--", "test"]
    assert "INSTALL" not in run.order()


def test_explicit_root_is_allowed(harness, answers) -> None:
    """FR-IN-3: --user=root is the one way to set up root."""
    prefix = _prefix(harness)
    run = harness.install(f"--prefix={harness.shown(prefix)}", f"--setup-file={harness.shown(answers)}",
                          "--user=root", sudo_user=None, STUB_RESULT=saved_result())
    assert run.code == 0, run.stderr
    assert run.calls("runuser")[2][:2] == ["-l", "root"]


def test_setup_runs_as_the_user_after_installing(harness, answers) -> None:
    """FR-IN-3, AC-11: runuser -l <sudo user> runs the launcher with the paths intact (spaces quoted)."""
    prefix = _prefix(harness)
    run = harness.install(f"--prefix={harness.shown(prefix)}", f"--setup-file={harness.shown(answers)}",
                          STUB_RESULT=saved_result())
    assert run.code == 0, run.stderr
    order = run.order()
    assert order.index("INSTALL") < order.index("launcher")
    test_r, mktemp, login = run.calls("runuser")[:3]
    assert test_r[:4] == ["-u", "alice", "--", "test"] and mktemp[:4] == ["-u", "alice", "--", "mktemp"]
    assert login[:3] == ["-l", "alice", "-c"]
    launcher = run.calls("launcher")[0]
    assert launcher[:4] == ["--setup-file", harness.shown(answers), "--setup-only", "--setup-result"]
    assert launcher[4].startswith(harness.shown(harness.root / "tmp") + "/sethlans-result.")


def test_relative_answers_file_is_taken_from_where_the_run_started(harness, answers) -> None:
    """AC-11: --setup-file=worker.ini resolves against makeself's USER_PWD, not the extract folder."""
    prefix = _prefix(harness)
    started_in = harness.shown(answers.parent)
    run = harness.install(f"--prefix={harness.shown(prefix)}", f"--setup-file={answers.name}",
                          USER_PWD=started_in, STUB_RESULT=saved_result())
    assert run.code == 0, run.stderr
    assert run.calls("launcher")[0][1] == f"{started_in}/{answers.name}"


@pytest.mark.parametrize("code, result, expected", [
    ("1", invalid_result("[worker] manager_url is missing"), 1),  # invalid answers
    ("2", failed_setup_result("the settings folder could not be prepared"), 2),
    ("0", "", 2),                                                 # exit 0 but no result is still a failure
], ids=["invalid-answers", "failed", "empty-result"])
def test_failed_setup_fails_the_install(harness, answers, code, result, expected) -> None:
    """FR-IN-3: a failed setup fails the install, showing the result and the log file."""
    prefix = _prefix(harness)
    run = harness.install(f"--prefix={harness.shown(prefix)}", f"--setup-file={harness.shown(answers)}",
                          STUB_CODE=code, STUB_RESULT=result)
    assert run.code == expected
    assert "unattended-setup.log" in run.stderr
    if result:
        assert result in run.stderr
