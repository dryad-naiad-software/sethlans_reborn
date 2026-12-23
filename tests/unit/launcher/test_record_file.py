# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The record file counts only when this account wrote it (#610)."""
from __future__ import annotations

import json
import os

import pytest

from launcher import record_file as rf
from shared import owner_only_acl
from shared.settings_file_io import atomic_replace, ensure_owner_only_dir
from tests.unit.launcher._record_fakes import entry


def _symlink_or_skip(link, target, **kwargs):
    try:
        link.symlink_to(target, **kwargs)
    except OSError:
        pytest.skip("this account cannot make symbolic links")


@pytest.fixture
def reports():
    return []


def _plant(settings_dir, data: bytes):
    path = rf.record_path(settings_dir)
    ensure_owner_only_dir(path.parent.parent)
    ensure_owner_only_dir(path.parent)
    atomic_replace(path, data)
    return path


def test_what_was_written_is_read_back(settings_dir, reports):
    """#610: the launcher and every child, owner-only."""
    launcher, child = entry("launcher", pid=5), entry("caddy", boot_id="b")

    rf.write(settings_dir, launcher, [child])

    assert owner_only_acl.verify_owner_only(rf.record_path(settings_dir))
    assert rf.read(settings_dir, reports.append) == rf.Reading(launcher, (child,))
    assert reports == []


def test_no_record_is_silent(settings_dir, reports):
    """#610: a first start has none."""
    assert rf.read(settings_dir, reports.append) == rf.Reading()
    assert reports == []


GOOD = entry().as_json()


@pytest.mark.parametrize("data", [
    b"not json", b"[]", b'{"children": 3}', b"[" * 30000,
    json.dumps({"children": [GOOD], "pad": "x" * rf.MAX_BYTES}).encode(),
], ids=["garbage", "not-an-object", "children-not-a-list", "deeply-nested", "over-64-KiB"])
def test_an_unusable_record_is_ignored_as_a_whole(settings_dir, reports, data):
    """#610: one line, nothing counted."""
    _plant(settings_dir, data)

    assert rf.read(settings_dir, reports.append) == rf.Reading()
    assert len(reports) == 1


@pytest.mark.parametrize("patch", [
    ("shared.owner_only_acl.is_owned_by_current_user", False),
    ("shared.settings_file_io._is_private", False),
], ids=["another-account", "writable-by-others"])
def test_a_record_that_is_not_ours_alone_is_ignored(mocker, settings_dir, reports, patch):
    """#610: the same rule elevated and as root."""
    _plant(settings_dir, json.dumps({"children": [GOOD]}).encode())
    mocker.patch(patch[0], return_value=patch[1])

    assert rf.read(settings_dir, reports.append) == rf.Reading()
    assert len(reports) == 1


def test_a_link_in_place_of_the_record_or_its_folder_is_ignored(tmp_path, settings_dir, reports):
    """#610: no link is followed."""
    other = tmp_path / "other"
    rf.write(other, None, [entry()])
    ensure_owner_only_dir(settings_dir)
    ensure_owner_only_dir(rf.record_path(settings_dir).parent)
    _symlink_or_skip(rf.record_path(settings_dir), rf.record_path(other))

    assert rf.read(settings_dir, reports.append) == rf.Reading()
    rf.record_path(settings_dir).unlink()
    rf.record_path(settings_dir).parent.rmdir()
    _symlink_or_skip(settings_dir / "setup", other / "setup", target_is_directory=True)
    assert rf.read(settings_dir, reports.append) == rf.Reading()
    assert len(reports) == 2


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFOs on this system")
def test_a_fifo_never_blocks_the_read(settings_dir, reports):
    """#610: a FIFO in place of the record is ignored."""
    ensure_owner_only_dir(settings_dir)
    ensure_owner_only_dir(settings_dir / "setup")
    os.mkfifo(rf.record_path(settings_dir), 0o600)

    assert rf.read(settings_dir, reports.append) == rf.Reading()
    assert len(reports) == 1


@pytest.mark.parametrize("field, value", [
    ("role", "blender"), ("role", ["worker"]), ("role", "launcher"), ("pid", 0), ("pid", -4), ("pid", True),
    ("pid", "100"), ("pid", 2 ** 40), ("started", float("nan")), ("started", 10 ** 400), ("started", None),
    ("boot_id", 1), ("exe", ""), ("exe", None),
])
def test_a_damaged_entry_is_dropped_and_the_rest_count(settings_dir, reports, field, value):
    """#610: wrong type, unknown role or bad number drops that entry with one line."""
    document = {"launcher": None, "children": [{**GOOD, field: value}, GOOD]}
    _plant(settings_dir, json.dumps(document).encode())

    assert rf.read(settings_dir, reports.append).children == (entry(),)
    assert len(reports) == 1


def test_the_report_of_an_unusable_record_is_printable_on_a_narrow_console(mocker, settings_dir, reports):
    """#610: ``--remove-data`` prints it; a path outside the code page must not stop the removal."""
    mocker.patch.object(rf, "_load", side_effect=PermissionError(13, "denied", "C:/Users/\u0141u/setup"))

    def _narrow(text):
        text.encode("ascii")
        reports.append(text)

    assert rf.read(settings_dir, _narrow) == rf.Reading()
    assert len(reports) == 1
