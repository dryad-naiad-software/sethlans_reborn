# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Is a recorded process still the recorded one (#610): a child in doubt is never stopped, the
launcher in doubt still runs."""
from __future__ import annotations

import os

import psutil
import pytest

from launcher import record_identity as ri
from shared.process_mark import StartMark
from tests.unit.launcher._record_fakes import EXE, System, entry


@pytest.fixture
def system(mocker):
    fake = System(mocker)
    fake.add()
    return fake


@pytest.mark.parametrize("change, expected", [
    ({}, ri.OURS),
    ({"mark": StartMark(50.9)}, ri.OURS),  # Windows and macOS: within 1 s
    ({"mark": StartMark(52.0)}, ri.GONE),  # the PID was given to another process
    ({"exe": "/usr/bin/blender"}, ri.NOT_OURS),
    ({"user": "someone"}, ri.NOT_OURS),
    ({"exe": psutil.AccessDenied()}, ri.NOT_OURS),
    ({"user": psutil.AccessDenied()}, ri.NOT_OURS),
    ({"mark": PermissionError()}, ri.NOT_OURS),
    ({"exe": psutil.ZombieProcess(100)}, ri.GONE),
], ids=["same", "close-time", "reused-pid", "other-program", "other-account", "program-denied",
        "account-denied", "mark-denied", "zombie"])
def test_a_child_counts_only_when_every_test_passes(system, change, expected):
    """#610: account, program and start mark must all match."""
    system.table[100].update(change)

    assert ri.look(entry()) == expected


@pytest.mark.parametrize("mark, expected", [
    (StartMark(50.0, "boot-a"), ri.OURS),
    (StartMark(51.0, "boot-a"), ri.GONE),  # Linux: the ticks are equal or it is another process
    (StartMark(50.0, "boot-b"), ri.GONE),
], ids=["same", "other-ticks", "other-boot"])
def test_on_linux_ticks_and_boot_id_must_be_equal(system, mark, expected):
    """#610: the Linux start mark, from fakes on any system."""
    system.table[100]["mark"] = mark

    assert ri.look(entry(boot_id="boot-a")) == expected


def test_a_missing_process_is_gone(system):
    """#610: nothing has the PID."""
    assert ri.look(entry(pid=7)) == ri.GONE


@pytest.mark.parametrize("effective, expected", [(1000, ri.OURS), (0, ri.NOT_OURS)])
def test_on_posix_the_account_is_the_effective_user(mocker, system, effective, expected):
    """#610: the POSIX path, faked (``os.geteuid`` does not exist on Windows)."""
    mocker.patch.object(ri.os, "geteuid", return_value=1000, create=True)
    mocker.patch("tests.unit.launcher._record_fakes.Process.uids", create=True,
                 return_value=mocker.Mock(effective=effective))

    assert ri.look(entry()) == expected


@pytest.mark.parametrize("change, alive", [
    ({}, True),
    ({"exe": psutil.AccessDenied()}, True),
    ({"user": psutil.AccessDenied()}, True),
    ({"exe": ""}, True),
    ({"mark": PermissionError()}, True),
    ({"user": "someone"}, False),
    ({"exe": "/usr/bin/other"}, False),
    ({"mark": StartMark(90.0)}, False),
], ids=["same", "program-denied", "account-denied", "program-empty", "mark-denied", "other-account",
        "other-program", "reused-pid"])
def test_the_launcher_in_doubt_still_runs(system, change, alive):
    """#610: only an account or program that can be read and differs makes it gone."""
    system.table[100].update(change)

    assert ri.launcher_looks_alive(entry(role="launcher")) is alive


@pytest.mark.parametrize("platform, frozen, role, own", [
    ("darwin", False, "worker", True), ("darwin", False, "caddy", False), ("darwin", True, "worker", False),
    ("linux", False, "worker", False), ("win32", False, "worker", False),
], ids=["macos-source", "macos-caddy", "macos-installed", "linux", "windows"])
def test_a_python_just_started_from_source_on_macos_is_recorded_as_what_it_becomes(
        mocker, system, platform, frozen, role, own):
    """#610: a framework Python starts itself again as another program; recorded as the first one,
    the next start would take it for a stranger and neither wait for it nor end it."""
    mocker.patch.object(ri, "sys", mocker.Mock(platform=platform))
    mocker.patch.object(ri, "is_frozen", return_value=frozen)
    system.add(pid=os.getpid(), exe="/Python.app/Contents/MacOS/Python")

    assert ri.describe(role, 100).exe == ("/Python.app/Contents/MacOS/Python" if own else EXE)
