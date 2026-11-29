# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.result_file` (FR-UA-5, FR-IN-5: the installers' result files)."""

from __future__ import annotations

import json
import os

import pytest

from launcher.result_file import ResultFile
from shared import owner_only_acl


def test_a_new_owner_only_file_holds_one_json_line(tmp_path):
    """FR-UA-5: the result file is new and owner-only from birth, with one JSON line."""
    result = ResultFile.create(str(tmp_path / "r.json"))
    result.write({"ok": True})
    result.close()

    assert (tmp_path / "r.json").read_bytes() == b'{"ok": true}\n'
    assert owner_only_acl.verify_owner_only(tmp_path / "r.json")
    assert json.loads((tmp_path / "r.json").read_text(encoding="utf-8")) == {"ok": True}


def test_an_existing_file_is_never_opened(tmp_path):
    """FR-UA-5: an existing name is refused and left as it was."""
    (tmp_path / "r.json").write_bytes(b"theirs")
    with pytest.raises(FileExistsError):
        ResultFile.create(str(tmp_path / "r.json"))
    assert (tmp_path / "r.json").read_bytes() == b"theirs"


def test_a_dangling_link_is_not_followed(tmp_path):
    """FR-UA-5: a link at the result path is refused; its target is never created."""
    try:
        os.symlink(tmp_path / "target.json", tmp_path / "r.json")
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot create a symlink here: {exc}")
    with pytest.raises(FileExistsError):
        ResultFile.create(str(tmp_path / "r.json"))
    assert not (tmp_path / "target.json").exists()
