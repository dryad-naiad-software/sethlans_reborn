# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for ``shared.process_mark`` (#610). The Linux parser runs on fake ``/proc`` data."""

import psutil
import pytest

from shared import process_mark
from shared.process_mark import ProcessGone, StartMark

# Field 3 is the state, field 22 the start ticks; the command name holds spaces and ")".
STAT = b"7 (a) b) (c) %s " + b" ".join(str(n).encode() for n in range(4, 22)) + b" 98765 23 24\n"


def _fake_proc(mocker, files):
    def read(name):
        value = files.get(name, FileNotFoundError(name))
        if isinstance(value, BaseException):
            raise value
        return value

    mocker.patch.object(process_mark, "_LINUX", True)
    mocker.patch.object(process_mark, "_read", side_effect=read)


def _files(state=b"S", **over):
    return {"7/stat": STAT % state, "self/stat": b"", process_mark._BOOT_ID: b"boot-1\n", **over}


def test_linux_mark_is_the_start_ticks_and_boot_id_and_reads_no_clock(mocker):
    """#610: field 22 counted after the last ")", with the boot id; no clock or psutil time takes part."""
    _fake_proc(mocker, _files())
    mocker.patch.object(process_mark, "psutil", None)

    assert process_mark.start_mark(7) == StartMark(98765, "boot-1")


@pytest.mark.parametrize("files", [
    pytest.param(_files(state=b"Z"), id="zombie"),
    pytest.param(_files(**{"7/stat": FileNotFoundError()}), id="no-such-process"),
    pytest.param(_files(**{"7/stat": ProcessLookupError()}), id="ended-while-read"),
])
def test_linux_gone(mocker, files):
    """#610: no process, or a zombie."""
    _fake_proc(mocker, files)

    with pytest.raises(ProcessGone):
        process_mark.start_mark(7)


@pytest.mark.parametrize("files", [
    pytest.param(_files(**{"7/stat": PermissionError()}), id="access-denied"),
    pytest.param({}, id="no-readable-proc"),
    pytest.param(_files(**{"7/stat": b"garbled"}), id="garbled"),
    pytest.param(_files(**{process_mark._BOOT_ID: PermissionError()}), id="no-boot-id"),
    pytest.param(_files(**{process_mark._BOOT_ID: b"\n"}), id="empty-boot-id"),
])
def test_linux_doubt_is_not_gone(mocker, files):
    """#610: what cannot be read raises something other than ProcessGone."""
    _fake_proc(mocker, files)

    with pytest.raises((OSError, ValueError)):
        process_mark.start_mark(7)


def _psutil(mocker, created=100.0, status="running"):
    mocker.patch.object(process_mark, "_LINUX", False)
    process = mocker.MagicMock()
    process.create_time.side_effect = [created]
    process.status.side_effect = [status]
    return mocker.patch.object(process_mark.psutil, "Process", return_value=process)


@pytest.mark.parametrize("status", ["running", psutil.AccessDenied()], ids=["running", "status-denied"])
def test_psutil_mark_is_the_create_time(mocker, status):
    """#610: Windows and macOS; a status that cannot be read does not hide the create time."""
    _psutil(mocker, status=status)

    assert process_mark.start_mark(7) == StartMark(100.0)


@pytest.mark.parametrize("over", [
    pytest.param({"created": psutil.NoSuchProcess(7)}, id="no-such-process"),
    pytest.param({"created": psutil.ZombieProcess(7)}, id="zombie-error"),
    pytest.param({"status": psutil.STATUS_ZOMBIE}, id="zombie-status"),
])
def test_psutil_gone(mocker, over):
    """#610: no process, or a zombie."""
    _psutil(mocker, **over)

    with pytest.raises(ProcessGone):
        process_mark.start_mark(7)


@pytest.mark.parametrize("error", [psutil.AccessDenied(), OSError("odd"), RuntimeError("odd")],
                         ids=["denied", "os-error", "other"])
def test_psutil_doubt_is_not_gone(mocker, error):
    """#610: an error that is not "no such process" passes through as itself."""
    _psutil(mocker, created=error)

    with pytest.raises(type(error)):
        process_mark.start_mark(7)


def test_no_psutil_is_a_doubt(mocker):
    """#610: without psutil nothing is ever found gone."""
    mocker.patch.object(process_mark, "_LINUX", False)
    mocker.patch.object(process_mark, "psutil", None)

    with pytest.raises(RuntimeError):
        process_mark.start_mark(7)


@pytest.mark.parametrize("first, second, same", [
    (StartMark(100.0), StartMark(100.9), True),
    (StartMark(100.0), StartMark(101.5), False),
    (StartMark(100, "a"), StartMark(100, "a"), True),
    (StartMark(100, "a"), StartMark(101, "a"), False),
    (StartMark(100, "a"), StartMark(100, "b"), False),
])
def test_same_mark(first, second, same):
    """#610: within a second by create time; by ticks and boot id only when equal."""
    assert process_mark.same_mark(first, second) is same
