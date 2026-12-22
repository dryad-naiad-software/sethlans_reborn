# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`shared.start_failure` (#359): the reason file a failing child writes."""
import io
import logging
import os
import sys

import pytest

from shared import owner_only_acl, start_failure


def test_report_writes_one_owner_only_reason_the_reader_returns(tmp_path, monkeypatch, capsys):
    """#359: the named file holds the reason as one line, owner-only; stderr keeps its line."""
    path = tmp_path / "manager-start.reason.json"
    monkeypatch.setenv(start_failure.REASON_FILE_ENV, str(path))

    start_failure.report("database error:\n é " + "x" * 600)

    assert start_failure.read(path) == ("database error: é " + "x" * 600)[:start_failure.MAX_CHARS]
    assert owner_only_acl.verify_owner_only(path)
    assert capsys.readouterr().err.startswith("[ERROR] database error: é ")


@pytest.mark.parametrize("named", [False, True], ids=["no-variable", "unwritable"])
def test_report_never_fails_the_exit(tmp_path, monkeypatch, capsys, named):
    """#359: without a named file, or when it cannot be written, the line is still printed and
    nothing is raised."""
    monkeypatch.delenv(start_failure.REASON_FILE_ENV, raising=False)
    if named:
        monkeypatch.setenv(start_failure.REASON_FILE_ENV, str(tmp_path / "missing" / "r.json"))

    start_failure.report("why")

    assert capsys.readouterr().err.splitlines()[0] == "[ERROR] why"
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("error", [OSError("broken pipe"), ValueError("closed file")], ids=["oserror", "closed"])
def test_a_broken_stderr_neither_raises_nor_loses_the_reason(tmp_path, monkeypatch, error):
    """#359: a stderr that cannot be written never replaces the caller's exit; the file is written."""
    class Broken(io.StringIO):
        def write(self, text):
            raise error

    path = tmp_path / "r.reason.json"
    monkeypatch.setenv(start_failure.REASON_FILE_ENV, str(path))
    monkeypatch.setattr(sys, "stderr", Broken())

    start_failure.report("why")

    assert start_failure.read(path) == "why"


def test_an_unwritable_file_and_a_closed_stderr_never_raise(tmp_path, monkeypatch):
    """#359: the warning about the unwritable file fails inside logging on a closed stderr; the
    caller's exit still goes on."""
    closed = io.StringIO()
    closed.close()
    monkeypatch.setenv(start_failure.REASON_FILE_ENV, str(tmp_path / "missing" / "r.json"))
    monkeypatch.setattr(start_failure.logger, "handlers", [logging.StreamHandler(closed)])
    monkeypatch.setattr(sys, "stderr", closed)

    start_failure.report("why")


@pytest.mark.skipif(os.name == "nt", reason="making a symbolic link needs a special right on Windows")
def test_read_refuses_a_linked_reason_file(tmp_path):
    """#359: a reason file that is a symbolic link is not followed."""
    target = tmp_path / "other.json"
    target.write_bytes(b'{"reason": "planted"}')
    link = tmp_path / "r.reason.json"
    link.symlink_to(target)

    assert start_failure.read(link) is None
